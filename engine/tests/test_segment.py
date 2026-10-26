"""Stage 3: ids, tables, and playback order."""
import json
import warnings
from pathlib import Path

import pytest
from ebooklib import epub
from jsonschema import Draft202012Validator

from book_narrator_engine import contracts as c
from book_narrator_engine.pipeline import chapters as ch
from book_narrator_engine.pipeline import extract as ex
from book_narrator_engine.pipeline import segment as sg

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "samples"
SCHEMA = json.loads(
    (ROOT / "shared" / "schemas" / "chapter.schema.json").read_text(encoding="utf-8")
)
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample corpus not present")

BOOKS = ["art-of-war", "meditations", "origin-of-species", "pride-and-prejudice", "the-republic"]


def _segment(stem):
    path = SAMPLES / "epub" / f"{stem}.epub"
    raw = ex.extract_epub(path, ch.detect_epub(epub.read_epub(str(path))))
    return sg.segment_book(raw)


@pytest.mark.parametrize("stem", BOOKS)
def test_output_validates_against_the_shared_schema(stem):
    validator = Draft202012Validator(SCHEMA)
    for chapter in _segment(stem):
        doc = json.loads(chapter.model_dump_json(exclude_none=True))
        errors = list(validator.iter_errors(doc))
        assert not errors, f"{chapter.id}: " + "; ".join(e.message for e in errors[:3])


@pytest.mark.parametrize("stem", BOOKS)
def test_ids_are_unique_within_each_chapter(stem):
    for chapter in _segment(stem):
        block_ids = [b.id for b in chapter.blocks]
        assert len(block_ids) == len(set(block_ids))
        sids = [u[0] for u in sg.speakable_units(chapter)]
        assert len(sids) == len(set(sids))


def test_ids_are_deterministic_across_runs():
    """Progress is stored by sentence id, so the same text must always yield the same ids."""
    first = [u for chapter in _segment("art-of-war") for u in sg.speakable_units(chapter)]
    second = [u for chapter in _segment("art-of-war") for u in sg.speakable_units(chapter)]
    assert first == second


def test_headings_are_never_split_into_sentences():
    """A heading is spoken whole, under its BLOCK id, so the splitter must not see it."""
    for chapter in _segment("origin-of-species"):
        for block in chapter.blocks:
            if isinstance(block, c.HeadingBlock):
                assert not hasattr(block, "sentences")
                assert block.text


def test_table_rows_each_get_a_sentence_id_and_spoken_form():
    tables = [
        b for chapter in _segment("art-of-war")
        for b in chapter.blocks if isinstance(b, c.TableBlock)
    ]
    assert tables
    for t in tables:
        for row in t.rows:
            assert row.id.startswith("s")
            assert row.text.startswith("Row ")
            assert row.cells


def test_row_text_names_the_columns():
    """A bare list of values is meaningless aloud; the header makes it comprehensible."""
    text = sg._row_text(["Protocol", "Layer"], ["TCP", "Transport"], 1)
    assert text == "Row 1. Protocol: TCP. Layer: Transport."


def test_row_text_without_a_header_still_reads():
    assert sg._row_text([], ["TCP", "Transport"], 2) == "Row 2. TCP. Transport."


def test_row_text_skips_empty_cells():
    assert sg._row_text(["A", "B"], ["x", ""], 1) == "Row 1. A: x."


def test_dehyphenation_rejoins_broken_words():
    assert sg.dehyphenate("state-\nment") == "statement"
    assert sg.dehyphenate("state- ment") == "statement"


def test_dehyphenation_leaves_real_compounds_alone():
    assert sg.dehyphenate("well-known author") == "well-known author"


def test_footnote_is_spoken_right_after_its_referencing_sentence():
    """Playback order differs from reading order: the note interrupts the flow."""
    chapter = c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[
            c.ParagraphBlock(id="b1", sentences=[
                c.Sentence(id="s1", text="Plain."),
                c.Sentence(id="s2", text="Has a note.", notes=["b3"]),
            ]),
            c.TableBlock(id="b2", rows=[c.TableRow(id="s3", cells=["a"], text="Row 1. a.")]),
            c.FootnoteBlock(id="b3", marker="1",
                            sentences=[c.Sentence(id="s4", text="The note.")]),
        ],
    )
    order = [sid for sid, _, _ in sg.speakable_units(chapter)]
    assert order == ["s1", "s2", "s4", "s3"], order
    assert order.index("s4") < order.index("s3"), "note precedes later content"


def test_unreferenced_footnote_is_still_read():
    """An orphan note is usually a parsing miss; dropping it would lose text silently."""
    chapter = c.Chapter(
        chapter=1, id="ch_001", title="t",
        blocks=[
            c.ParagraphBlock(id="b1", sentences=[c.Sentence(id="s1", text="Body.")]),
            c.FootnoteBlock(id="b2", marker="1",
                            sentences=[c.Sentence(id="s2", text="Orphan note.")]),
        ],
    )
    assert [sid for sid, _, _ in sg.speakable_units(chapter)] == ["s1", "s2"]


def test_figure_ids_are_unique_across_the_whole_book():
    """Block and sentence ids restart each chapter; figure ids must not."""
    seen = []
    for chapter in _segment("pride-and-prejudice"):
        seen += [b.figure_id for b in chapter.blocks if isinstance(b, c.FigureBlock)]
    assert len(seen) > 10
    assert len(seen) == len(set(seen))
