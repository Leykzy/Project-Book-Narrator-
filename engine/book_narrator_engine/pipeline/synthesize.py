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

Loudness is normalised ONCE PER CHAPTER, with one constant gain - see
`_loudness_gain_db`. Per-sentence normalisation is the thing to avoid: it drags
every line to the same loudness, so a whisper and a shout come out equal, which
destroys exactly the expressiveness an expressive engine was chosen for. It also
pumps audibly across a sentence boundary. A single chapter-wide gain fixes the
level without touching the relative dynamics inside it.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from os import cpu_count
from pathlib import Path

import numpy as np

from .. import loudness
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

# Loudness lives in its own module because the voice store levels reference
# clips with exactly the same rule - see `loudness.py`, which also explains
# why the target is -20 LUFS and not the -16 podcast convention.
LOUDNESS_TARGET_LUFS = loudness.TARGET_LUFS
TRUE_PEAK_CEILING_DBTP = loudness.TRUE_PEAK_CEILING_DBTP


@dataclass
class ChapterAudio:
    chapter_id: str
    audio_path: Path
    timings_path: Path
    duration_ms: int
    units: int
    skipped: list[str]
    #: What the chapter measured before normalisation, and the one constant
    #: gain applied to it. Reported rather than hidden so a book whose
    #: chapters come out at different levels can be diagnosed from the job
    #: log instead of by ear. None when normalisation was off or ffmpeg
    #: could not measure.
    measured_lufs: float | None = None
    gain_db: float = 0.0
    #: How many dB the limiter had to take off the loudest peaks, after the
    #: gain brought the chapter to target. 0 means it never engaged.
    limit_db: float = 0.0
    #: True when the limiter engaged at all. Kept under its old name because
    #: the job log and its tests already speak of "peak limited" chapters.
    peak_limited: bool = False
    #: What the ENCODED chapter actually measures. This, not the plan, is
    #: what a listener hears, and the spread of these across a book is the
    #: number that says whether it plays evenly.
    final_lufs: float | None = None
    #: Sentences the engine could not say. `skipped` also holds these, among
    #: figures that were never meant to be spoken; this is only the failures.
    failed: list[str] = field(default_factory=list)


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


# ---- loudness ------------------------------------------------------------


def _loudness_gain_db(
    measured_lufs: float,
    measured_peak_dbtp: float,
    target_lufs: float = LOUDNESS_TARGET_LUFS,
    ceiling_dbtp: float = TRUE_PEAK_CEILING_DBTP,
) -> float:
    """Thin wrapper over `loudness.gain_db`, kept for Stage 5's own tests."""
    return loudness.gain_db(
        loudness.Loudness(measured_lufs, measured_peak_dbtp),
        target_lufs=target_lufs,
        ceiling_dbtp=ceiling_dbtp,
    )


def _encode_raw_to_opus(
    raw_path: Path,
    out_path: Path,
    sample_rate: int,
    gain_db: float = 0.0,
    limit: bool = False,
) -> None:
    """Encode a raw f32 file to Opus: one constant gain, then the limiter.

    Order matters. The gain is what sets the chapter's level; the limiter
    only trims the peaks that gain pushed over the ceiling. The other way
    round would limit at the old level and then raise the peaks straight
    back over it.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        _ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
        "-f", "f32le", "-ar", str(sample_rate), "-ac", "1", "-i", str(raw_path),
    ]
    chain = []
    if abs(gain_db) >= loudness.MIN_GAIN_DB:
        chain.append(f"volume={gain_db:.2f}dB")
    if limit:
        chain.append(loudness.limiter_filter())
    if chain:
        command += ["-af", ",".join(chain)]
    command += ["-c:a", "libopus", "-b:a", OPUS_BITRATE, "-vbr", "on",
                "-application", "voip", str(out_path)]
    done = subprocess.run(command, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError(
            f"ffmpeg failed: {done.stderr.decode(errors='replace')[:400]}"
        )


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
    normalise_loudness: bool = True,
    target_lufs: float = LOUDNESS_TARGET_LUFS,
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
    failed: list[str] = []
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

    # Normalising the chapter as a whole means knowing its loudness, and that
    # is not known until the last sentence is in. So the audio lands in a raw
    # file first and is encoded once afterwards, with the gain applied in the
    # same pass. Still streaming - memory holds one batch, not one chapter -
    # at the cost of one transient file (~69 MB for twelve minutes) and one
    # extra read. Without normalisation the encoder is fed directly and no
    # temp file is written at all.
    raw_path = out_dir / f"{chapter.id}.raw.f32" if normalise_loudness else None
    sink = None
    encoder = None
    if raw_path is not None:
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        sink = raw_path.open("wb")
        write = sink.write
    else:
        encoder = _opus_encoder(audio_path, engine.sample_rate)
        write = encoder.stdin.write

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
                        failed.append(sid)
                        continue
                    write(np.ascontiguousarray(clip, dtype=np.float32).tobytes())
                    spans.append((sid, kind, cursor, cursor + clip.size))
                    cursor += clip.size
                    write(gap_bytes)
                    cursor += gap.size
                del clips
    except BaseException:
        if encoder is not None:
            encoder.kill()
        if sink is not None:
            sink.close()
            raw_path.unlink(missing_ok=True)
        raise

    measured_lufs: float | None = None
    final_lufs: float | None = None
    measured = None
    gain_db = 0.0
    limit_db = 0.0
    peak_limited = False
    if encoder is not None:
        _finish_encoder(encoder)
    else:
        sink.close()
        try:
            measured = loudness.measure(raw_path, raw_rate=engine.sample_rate)
            if measured is not None:
                measured_lufs = measured.lufs
                # To the target every time, with the limiter taking the
                # peaks. See `loudness.master_plan` for why stopping at the
                # peak ceiling made the chapters of one book disagree.
                plan = loudness.master_plan(measured, target_lufs=target_lufs)
                gain_db = plan.gain_db
                limit_db = plan.limit_db
                peak_limited = plan.limited
            _encode_raw_to_opus(
                raw_path, audio_path, engine.sample_rate, gain_db,
                limit=peak_limited,
            )
            if measured is not None:
                final = loudness.measure(audio_path)
                final_lufs = final.lufs if final else None
                # The limiter removes a little loudness along with the peaks,
                # and how much depends on how often the voice has them:
                # measured 0.05 LU on real narration, 1.1 LU on a voice full
                # of hard transients. Left alone, that difference would set
                # chapters apart again in a smaller way. So once, and only
                # when it matters, the gain is corrected and the chapter is
                # re-encoded - from the raw audio, never Opus to Opus.
                shortfall = target_lufs - final_lufs if final_lufs is not None else 0.0
                if (
                    peak_limited
                    and abs(shortfall) > loudness.SETTLE_TOLERANCE_LU
                    and limit_db < loudness.MAX_LIMIT_DB
                ):
                    room = loudness.MAX_LIMIT_DB - limit_db
                    step = min(shortfall, room)
                    gain_db += step
                    limit_db += step
                    _encode_raw_to_opus(
                        raw_path, audio_path, engine.sample_rate, gain_db,
                        limit=True,
                    )
                    final = loudness.measure(audio_path)
                    final_lufs = final.lufs if final else final_lufs
        finally:
            raw_path.unlink(missing_ok=True)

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
        measured_lufs=measured_lufs,
        gain_db=gain_db,
        limit_db=limit_db,
        peak_limited=peak_limited,
        final_lufs=final_lufs,
        failed=failed,
    )


def figure_descriptions(figures_json: Path) -> dict[str, str]:
    """Load figure id -> spoken description, for chapters that contain figures."""
    if not figures_json.is_file():
        return {}
    data = Figures.model_validate_json(figures_json.read_text(encoding="utf-8"))
    return {f.id: f.description for f in data.figures if f.description}
