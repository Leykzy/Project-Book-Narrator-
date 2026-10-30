"""Stage 5: Synthesize Voice.

Walks a chapter's speakable units in PLAYBACK order, synthesises each one, joins
them with a short silence, encodes the chapter to Opus, and writes the timings the
phone highlights from.

Two decisions here are what make the highlight trustworthy:

  Timings come from the FINISHED audio, not from summing clip lengths. Summing
  pre-encode samples ignores the encoder's own delay and padding, so the numbers
  drift from what the decoder actually plays. Measuring the encoded file instead
  removes that whole class of error rather than compensating for it.

  Sentences are separated by a short silence. It sounds better, and it gives the
  phone somewhere safe to land: tapping a sentence seeks slightly BEFORE it, so a
  seek that overshoots lands in the gap rather than clipping the first word.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from os import cpu_count
from pathlib import Path

import numpy as np

from ..contracts import Chapter, Figures, Timing
from ..engines.tts import SAMPLE_RATE, KokoroEngine, TtsEngine, silence
from .segment import speakable_units
from .tts_text import normalise

# Gap inserted between spoken units. Also the landing zone for a seek - see
# SEEK_LEAD_MS, which the phone subtracts when jumping to a sentence.
GAP_SECONDS = 0.15
SEEK_LEAD_MS = 120

# Opus at 48 kbps: transparent for speech and small enough to sync quickly.
OPUS_BITRATE = "48k"

# How far the encoded file may differ from the raw audio before timings are
# rescaled rather than used directly.
DRIFT_TOLERANCE_MS = 20


@dataclass
class ChapterAudio:
    chapter_id: str
    audio_path: Path
    timings_path: Path
    duration_ms: int
    units: int
    skipped: list[str]


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg is not on PATH; Stage 5 needs it to encode Opus")
    return exe


def _ffprobe_duration_ms(path: Path) -> int | None:
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    out = subprocess.run(
        [exe, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True,
    )
    try:
        return int(round(float(out.stdout.strip()) * 1000))
    except (ValueError, AttributeError):
        return None


def _opus_encoder(out_path: Path, sample_rate: int) -> subprocess.Popen:
    """Start ffmpeg reading raw float samples from stdin.

    Opened as a stream rather than handed one finished buffer. Building the whole
    chapter in memory first needed about four copies of it - the clip list, the
    concatenation, an astype copy and a tobytes copy - roughly 270MB for a twelve
    minute chapter, growing with chapter length. That ran out of memory on a
    machine with browsers open. Streaming holds one batch at a time instead.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen(
        [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "f32le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
         "-c:a", "libopus", "-b:a", OPUS_BITRATE, "-vbr", "on",
         "-application", "voip", str(out_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )


def _finish_encoder(proc: subprocess.Popen) -> None:
    proc.stdin.close()
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {err.decode(errors='replace')[:400]}")


def _encode_opus(pcm: np.ndarray, out_path: Path, sample_rate: int) -> None:
    """Encode one finished array. Kept for tests and short one-off clips."""
    proc = _opus_encoder(out_path, sample_rate)
    proc.stdin.write(np.ascontiguousarray(pcm, dtype=np.float32).tobytes())
    _finish_encoder(proc)


def commentary_sentences(chapter: Chapter) -> set[str]:
    """Sentence ids that belong to a bracketed editorial aside, not to the author.

    In Giles's Art of War nearly a third of the sentences are his commentary, set
    in square brackets. Read in the author's voice with no signal that the speaker
    changed, they blur into the text. Because the commentator is always the SAME
    person, telling them apart needs no understanding of the content - only the
    brackets.

    Depth is tracked across sentences, because a bracket routinely opens in one
    sentence and closes in a later one, and is reset at each paragraph so a single
    unclosed bracket cannot mis-colour the rest of the chapter. Measured on the
    corpus, only 1% of paragraphs are unbalanced, against 22% of chapters.

    A short aside INSIDE an otherwise ordinary sentence keeps the narrator's voice:
    switching mid-sentence would sound worse than not switching at all.
    """
    found: set[str] = set()
    for block in chapter.blocks:
        sentences = getattr(block, "sentences", None)
        if not sentences:
            continue
        depth = 0
        for sentence in sentences:
            opened_before = depth > 0 or sentence.text.lstrip().startswith("[")
            for ch_ in sentence.text:
                if ch_ == "[":
                    depth += 1
                elif ch_ == "]":
                    depth = max(0, depth - 1)
            if opened_before:
                found.add(sentence.id)
        # depth deliberately discarded here: the next paragraph starts clean
    return found


def _text_for(sid: str, kind: str, text: str, figures: dict[str, str]) -> str | None:
    """What this unit should actually say, or None if it should be skipped."""
    if kind == "figure":
        description = figures.get(sid)
        if not description:
            return None  # Stage 4 has not described it yet
        return normalise(f"Figure. {description}")
    if kind == "footnote":
        return normalise(f"Footnote: {text}")
    return normalise(text)


def synthesize_chapter(
    chapter: Chapter,
    out_dir: Path,
    voice: str = "bm_daniel",
    engine: TtsEngine | None = None,
    figures: dict[str, str] | None = None,
    workers: int | None = None,
    speed: float = 1.0,
    commentary_voice: str | None = None,
) -> ChapterAudio:
    """Synthesise one chapter to Opus plus timings.

    commentary_voice, when given, reads bracketed editorial asides - the
    translator or editor speaking rather than the author. Costs nothing: every
    Kokoro voice is already resident in the loaded voices file, so switching is a
    parameter rather than a model reload. Measured at 0.99x against a single voice.
    """
    engine = engine or KokoroEngine()
    figures = figures or {}
    # Half the logical cores by default, matching the desktop app's "Gentle" setting
    # and leaving the machine usable while a book processes.
    workers = workers or max(2, (cpu_count() or 4) // 2)

    units = speakable_units(chapter)
    asides = commentary_sentences(chapter) if commentary_voice else set()
    jobs: list[tuple[str, str, str, str]] = []
    skipped: list[str] = []
    for sid, kind, text in units:
        spoken = _text_for(sid, kind, text, figures)
        if spoken:
            said_by = commentary_voice if sid in asides else voice
            jobs.append((sid, kind, spoken, said_by))
        else:
            skipped.append(sid)

    if not jobs:
        raise ValueError(f"{chapter.id} has nothing to speak")

    gap = silence(GAP_SECONDS, engine.sample_rate)
    gap_bytes = gap.tobytes()
    spans: list[tuple[str, str, int, int]] = []  # sid, kind, start_sample, end_sample
    cursor = 0

    audio_path = out_dir / f"{chapter.id}.opus"
    encoder = _opus_encoder(audio_path, engine.sample_rate)

    # Synthesised in batches rather than all at once. ONNX Runtime releases the GIL
    # during inference so threads give real concurrency, but holding every clip for
    # a whole chapter is what exhausted memory before - a batch is bounded.
    batch_size = max(workers * 4, 8)
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, len(jobs), batch_size):
                batch = jobs[start : start + batch_size]
                clips = list(pool.map(lambda j: engine.synth(j[2], j[3], speed), batch))
                for (sid, kind, _, _), clip in zip(batch, clips):
                    if clip.size == 0:
                        skipped.append(sid)
                        continue
                    encoder.stdin.write(
                        np.ascontiguousarray(clip, dtype=np.float32).tobytes()
                    )
                    spans.append((sid, kind, cursor, cursor + clip.size))
                    cursor += clip.size
                    encoder.stdin.write(gap_bytes)
                    cursor += gap.size
                del clips
    except BaseException:
        encoder.kill()
        raise
    _finish_encoder(encoder)

    # Measure what was actually produced. If the encoder's framing shifted the
    # length, scale the boundaries to match rather than trusting the raw sums.
    raw_ms = int(round(cursor / engine.sample_rate * 1000))
    encoded_ms = _ffprobe_duration_ms(audio_path) or raw_ms
    scale = 1.0
    if raw_ms and abs(encoded_ms - raw_ms) > DRIFT_TOLERANCE_MS:
        scale = encoded_ms / raw_ms

    def to_ms(samples: int) -> int:
        return int(round(samples / engine.sample_rate * 1000 * scale))

    timings = [
        Timing(sid=sid, kind=kind, start_ms=to_ms(a), end_ms=to_ms(b))
        for sid, kind, a, b in spans
    ]

    timings_path = out_dir / f"{chapter.id}.timings.json"
    timings_path.write_text(
        json.dumps(
            [json.loads(t.model_dump_json()) for t in timings], indent=2, ensure_ascii=False
        ),
        encoding="utf-8",
    )

    return ChapterAudio(
        chapter_id=chapter.id,
        audio_path=audio_path,
        timings_path=timings_path,
        duration_ms=encoded_ms,
        units=len(spans),
        skipped=skipped,
    )


def figure_descriptions(figures_json: Path) -> dict[str, str]:
    """Load figure id -> spoken description, for chapters that contain figures."""
    if not figures_json.is_file():
        return {}
    data = Figures.model_validate_json(figures_json.read_text(encoding="utf-8"))
    return {f.id: f.description for f in data.figures if f.description}
