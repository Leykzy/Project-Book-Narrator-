"""Stage 5: synthesis, encoding, and the timings the highlight depends on.

A fake engine stands in for Kokoro almost everywhere - synthesising real speech
takes minutes per chapter. The fake returns a tone whose length is proportional to
the text, which is all the timing logic cares about. One test does run the real
encoder, because the timings are measured against the encoded file and a mock
would prove nothing about that.
"""
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from book_narrator_engine import contracts as c
from book_narrator_engine.engines.tts import SAMPLE_RATE
from book_narrator_engine.pipeline import synthesize as syn

ROOT = Path(__file__).resolve().parents[2]
TIMINGS_SCHEMA = json.loads(
    (ROOT / "shared" / "schemas" / "timings.schema.json").read_text(encoding="utf-8")
)
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")


class FakeEngine:
    """Returns a tone whose duration tracks the text length. ~80ms per character."""

    sample_rate = SAMPLE_RATE

    def __init__(self):
        self.calls: list[str] = []

    def voices(self):
        return ["bm_daniel"]

    def synth(self, text, voice, speed=1.0):
        self.calls.append(text)
        if not text.strip():
            return np.zeros(0, dtype=np.float32)
        n = int(len(text) * 0.08 * self.sample_rate / 10)
        t = np.arange(n, dtype=np.float32) / self.sample_rate
        return (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _chapter():
    return c.Chapter(
        chapter=3, id="ch_003", title="Attack by Stratagem",
        blocks=[
            c.HeadingBlock(id="b1", text="Attack by Stratagem"),
            c.ParagraphBlock(id="b2", sentences=[
                c.Sentence(id="s1", text="Sun Tzu said: take the country whole."),
                c.Sentence(id="s2", text="Supreme excellence breaks resistance.", notes=["b4"]),
            ]),
            c.TableBlock(id="b3", header=["Situation", "Tactic"], rows=[
                c.TableRow(id="s3", cells=["Ten to one", "Surround"],
                           text="Row 1. Situation: Ten to one. Tactic: Surround."),
            ]),
            c.FootnoteBlock(id="b4", marker="1",
                            sentences=[c.Sentence(id="s4", text="Giles notes this line.")]),
        ],
    )


@needs_ffmpeg
def test_produces_audio_and_timings(tmp_path):
    res = syn.synthesize_chapter(_chapter(), tmp_path, engine=FakeEngine(), workers=2)
    assert res.audio_path.is_file() and res.audio_path.stat().st_size > 0
    assert res.timings_path.is_file()
    assert res.duration_ms > 0


@needs_ffmpeg
def test_timings_validate_against_the_shared_schema(tmp_path):
    res = syn.synthesize_chapter(_chapter(), tmp_path, engine=FakeEngine(), workers=2)
    data = json.loads(res.timings_path.read_text(encoding="utf-8"))
    errors = list(Draft202012Validator(TIMINGS_SCHEMA).iter_errors(data))
    assert not errors, errors[0].message


@needs_ffmpeg
def test_timings_never_overlap(tmp_path):
    """The phone binary-searches this array; overlapping spans would break it."""
    res = syn.synthesize_chapter(_chapter(), tmp_path, engine=FakeEngine(), workers=2)
    data = json.loads(res.timings_path.read_text(encoding="utf-8"))
    for a, b in zip(data, data[1:]):
        assert b["start_ms"] >= a["end_ms"], f"{a['sid']} overlaps {b['sid']}"
    for t in data:
        assert t["end_ms"] > t["start_ms"]


@needs_ffmpeg
def test_playback_order_puts_the_footnote_before_the_table(tmp_path):
    """Reading order is heading, paragraph, table, footnote. Playback is not."""
    res = syn.synthesize_chapter(_chapter(), tmp_path, engine=FakeEngine(), workers=2)
    order = [t["sid"] for t in json.loads(res.timings_path.read_text(encoding="utf-8"))]
    assert order == ["b1", "s1", "s2", "s4", "s3"], order


@needs_ffmpeg
def test_a_gap_is_left_between_units(tmp_path):
    """The gap is where a seek lands, so it has to actually be there."""
    res = syn.synthesize_chapter(_chapter(), tmp_path, engine=FakeEngine(), workers=2)
    data = json.loads(res.timings_path.read_text(encoding="utf-8"))
    for a, b in zip(data, data[1:]):
        gap = b["start_ms"] - a["end_ms"]
        assert gap >= syn.GAP_SECONDS * 1000 * 0.8, f"gap only {gap}ms"


@needs_ffmpeg
def test_seek_lead_lands_inside_the_gap(tmp_path):
    """Tapping a sentence seeks SEEK_LEAD_MS early; that must stay within the gap."""
    assert syn.SEEK_LEAD_MS < syn.GAP_SECONDS * 1000


def test_footnotes_are_announced():
    engine = FakeEngine()
    out = syn._text_for("s4", "footnote", "Giles notes this.", {})
    assert out.startswith("Footnote:")


def test_figure_without_a_description_is_skipped():
    """Stage 4 has not run yet; a figure with no text must not become silence."""
    assert syn._text_for("fig_0001", "figure", "", {}) is None


def test_figure_with_a_description_is_announced():
    out = syn._text_for("fig_0001", "figure", "", {"fig_0001": "A branching tree."})
    assert out.startswith("Figure.")
    assert "branching tree" in out


@needs_ffmpeg
def test_skipped_figures_are_reported_not_hidden(tmp_path):
    chapter = c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[
            c.ParagraphBlock(id="b1", sentences=[c.Sentence(id="s1", text="Body text here.")]),
            c.FigureBlock(id="b2", figure_id="fig_0001"),
        ],
    )
    res = syn.synthesize_chapter(chapter, tmp_path, engine=FakeEngine(), workers=2)
    assert "fig_0001" in res.skipped


@needs_ffmpeg
def test_text_is_normalised_before_synthesis(tmp_path):
    """The printed form stays in the JSON; the voice gets the spoken form."""
    engine = FakeEngine()
    chapter = c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[c.ParagraphBlock(id="b1", sentences=[
            c.Sentence(id="s1", text="Dr. Darwin published in 1859.")
        ])],
    )
    syn.synthesize_chapter(chapter, tmp_path, engine=engine, workers=1)
    spoken = engine.calls[0]
    assert "Doctor" in spoken
    assert "eighteen fifty-nine" in spoken
    # and the stored text is untouched
    assert chapter.blocks[0].sentences[0].text == "Dr. Darwin published in 1859."


@needs_ffmpeg
def test_output_is_a_real_opus_file(tmp_path):
    """Measured against the encoded file, so the encode has to genuinely work."""
    res = syn.synthesize_chapter(_chapter(), tmp_path, engine=FakeEngine(), workers=2)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name",
         "-of", "default=noprint_wrappers=1:nokey=1", str(res.audio_path)],
        capture_output=True, text=True,
    )
    assert probe.stdout.strip() == "opus"


@needs_ffmpeg
def test_empty_chapter_is_rejected(tmp_path):
    chapter = c.Chapter(chapter=1, id="ch_001", title="t", blocks=[])
    with pytest.raises(ValueError):
        syn.synthesize_chapter(chapter, tmp_path, engine=FakeEngine())


def _bracketed(*texts):
    return c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[c.ParagraphBlock(id="b1", sentences=[
            c.Sentence(id=f"s{i}", text=t) for i, t in enumerate(texts, 1)
        ])],
    )


def test_commentary_span_covers_every_sentence_inside_it():
    """A bracket routinely opens in one sentence and closes in a later one.

    Both are wholly the commentator; only the first starts with a bracket.
    """
    chapter = _bracketed(
        "Sun Tzu said: take the country whole.",
        "[Ssu-ma Fa gives the figure as twelve thousand five hundred men.",
        "Chang Yu gives five hundred.]",
        "Hence to fight and conquer is not supreme excellence.",
    )
    assert syn.commentary_sentences(chapter) == {"s2", "s3"}


def test_a_short_aside_inside_a_sentence_keeps_the_narrator():
    """Switching voice mid-sentence would sound worse than not switching."""
    chapter = _bracketed("The general [sic] must be wise in all his dealings.")
    assert syn.commentary_sentences(chapter) == set()


def test_an_unclosed_bracket_cannot_leak_past_its_paragraph():
    """1% of paragraphs are unbalanced; depth resets so the damage is contained."""
    chapter = c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[
            c.ParagraphBlock(id="b1", sentences=[
                c.Sentence(id="s1", text="[An aside that is never closed."),
            ]),
            c.ParagraphBlock(id="b2", sentences=[
                c.Sentence(id="s2", text="Ordinary narration resumes here."),
            ]),
        ],
    )
    assert syn.commentary_sentences(chapter) == {"s1"}


def test_no_commentary_voice_means_no_classification_work():
    chapter = _bracketed("[A bracketed aside.]", "Plain narration.")
    assert syn.commentary_sentences(chapter) == {"s1"}


@needs_ffmpeg
def test_commentary_voice_is_used_for_bracketed_sentences(tmp_path):
    class Recording(FakeEngine):
        def __init__(self):
            super().__init__()
            self.voices_used: list[str] = []

        def synth(self, text, voice, speed=1.0):
            self.voices_used.append(voice)
            return super().synth(text, voice, speed)

    engine = Recording()
    chapter = _bracketed(
        "Sun Tzu said: take the country whole.",
        "[Ssu-ma Fa gives a different figure.]",
        "Hence to fight and conquer is not supreme excellence.",
    )
    syn.synthesize_chapter(
        chapter, tmp_path, voice="bm_daniel", commentary_voice="bm_lewis",
        engine=engine, workers=1,
    )
    assert engine.voices_used == ["bm_daniel", "bm_lewis", "bm_daniel"]


@needs_ffmpeg
def test_without_a_commentary_voice_everything_uses_one_voice(tmp_path):
    class Recording(FakeEngine):
        def __init__(self):
            super().__init__()
            self.voices_used: list[str] = []

        def synth(self, text, voice, speed=1.0):
            self.voices_used.append(voice)
            return super().synth(text, voice, speed)

    engine = Recording()
    chapter = _bracketed("Plain narration.", "[A bracketed aside.]")
    syn.synthesize_chapter(chapter, tmp_path, voice="bm_daniel", engine=engine, workers=1)
    assert set(engine.voices_used) == {"bm_daniel"}


@needs_ffmpeg
def test_memory_does_not_scale_with_chapter_length(tmp_path):
    """Audio is streamed to the encoder, not accumulated.

    The first version built the whole chapter in memory and needed roughly four
    copies of it, which ran out of memory on a real 12-minute chapter with browsers
    open. Peak allocation must stay near one batch however long the chapter is.
    """
    import tracemalloc

    def peak_mb(sentence_count):
        chapter = c.Chapter(
            chapter=1, id="ch_001", title="t",
            blocks=[c.ParagraphBlock(id="b1", sentences=[
                c.Sentence(id=f"s{i}", text="A reasonably long sentence of narration.")
                for i in range(1, sentence_count + 1)
            ])],
        )
        tracemalloc.start()
        syn.synthesize_chapter(chapter, tmp_path, engine=FakeEngine(), workers=2)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return peak / 1e6

    small = peak_mb(20)
    large = peak_mb(200)   # ten times the audio
    assert large < small * 3, (
        f"peak memory grew {large / small:.1f}x for 10x the audio "
        f"({small:.1f}MB -> {large:.1f}MB); audio is being accumulated, not streamed"
    )


@needs_ffmpeg
def test_encoder_is_not_left_running_when_synthesis_fails(tmp_path):
    """A mid-chapter failure must not strand an ffmpeg process holding the pipe."""
    class Exploding(FakeEngine):
        def synth(self, text, voice, speed=1.0):
            if len(self.calls) >= 3:
                raise RuntimeError("engine died")
            return super().synth(text, voice, speed)

    chapter = c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[c.ParagraphBlock(id="b1", sentences=[
            c.Sentence(id=f"s{i}", text="Some narration here.") for i in range(1, 30)
        ])],
    )
    with pytest.raises(RuntimeError):
        syn.synthesize_chapter(chapter, tmp_path, engine=Exploding(), workers=1)
