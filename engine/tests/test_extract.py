"""Stage 2a: EPUB extraction into chapters of raw blocks."""
import warnings
from pathlib import Path

import pytest
from ebooklib import epub

from book_narrator_engine.pipeline import chapters as ch
from book_narrator_engine.pipeline import extract as ex

warnings.filterwarnings("ignore")

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample corpus not present")


def _run(stem):
    path = SAMPLES / "epub" / f"{stem}.epub"
    plan = ch.detect_epub(epub.read_epub(str(path)))
    return ex.extract_epub(path, plan)


# Verified by hand against each book, not copied from program output.
EXPECTED_BODY = {
    "art-of-war": 13,
    "meditations": 12,
    "origin-of-species": 14,
    "pride-and-prejudice": 61,
    "the-republic": 10,
}


@pytest.mark.parametrize("stem,expected", sorted(EXPECTED_BODY.items()))
def test_body_chapter_count_matches_the_actual_book(stem, expected):
    chapters = _run(stem)
    body = [c for c in chapters if c.kind == "body"]
    assert len(body) == expected


@pytest.mark.parametrize("stem", sorted(EXPECTED_BODY))
def test_every_chapter_has_content(stem):
    for c in _run(stem):
        assert c.blocks, f"{c.title} came out empty"


@pytest.mark.parametrize("stem", sorted(EXPECTED_BODY))
def test_merging_never_loses_text(stem):
    """The whole point of merging forward is that nothing is discarded."""
    path = SAMPLES / "epub" / f"{stem}.epub"
    plan = ch.detect_epub(epub.read_epub(str(path)))
    merged = ex.extract_epub(path, plan)
    # Re-run with merging effectively disabled and compare total characters.
    unmerged = ex.merge_thin_chapters(
        [c for c in _raw_chapters(path, plan) if c.blocks], min_chars=0
    )
    assert sum(c.char_count for c in merged) == sum(c.char_count for c in unmerged)


def _raw_chapters(path, plan):
    """extract_epub with the merge step bypassed, for the loss test above."""
    import book_narrator_engine.pipeline.extract as mod

    real = mod.merge_thin_chapters
    mod.merge_thin_chapters = lambda chapters, min_chars=0: chapters
    try:
        return mod.extract_epub(path, plan)
    finally:
        mod.merge_thin_chapters = real


def test_thin_chapters_merge_forward_into_the_next_real_one():
    """Meditations opens Book One with two fragments that belong to the book after."""
    body = [c for c in _run("meditations") if c.kind == "body"]
    first = body[0]
    assert first.title == "THE FIRST BOOK"
    headings = [b.text for b in first.blocks if b.kind == "heading"]
    assert "HIS FIRST BOOK" in headings, "the merged heading must survive as content"
    assert first.char_count > 20_000


def test_forward_merge_prefers_the_following_chapter():
    thin = ex.RawChapter("Heading only", "body", [ex.RawBlock("heading", "Heading only")])
    before = ex.RawChapter("Before", "body", [ex.RawBlock("paragraph", "x" * 5000)])
    after = ex.RawChapter("After", "body", [ex.RawBlock("paragraph", "y" * 5000)])
    out = ex.merge_thin_chapters([before, thin, after], min_chars=1500)
    assert [c.title for c in out] == ["Before", "After"]
    assert out[1].blocks[0].text == "Heading only", "should land at the front of 'After'"


def test_trailing_thin_chapter_merges_backward():
    """Nothing follows it, so the only home is the chapter before."""
    big = ex.RawChapter("Big", "body", [ex.RawBlock("paragraph", "x" * 5000)])
    tail = ex.RawChapter("Tail", "body", [ex.RawBlock("paragraph", "short")])
    out = ex.merge_thin_chapters([big, tail], min_chars=1500)
    assert len(out) == 1
    assert out[0].blocks[-1].text == "short"


def test_a_run_of_thin_chapters_accumulates():
    thins = [ex.RawChapter(f"t{i}", "body", [ex.RawBlock("heading", f"t{i}")]) for i in range(3)]
    real = ex.RawChapter("Real", "body", [ex.RawBlock("paragraph", "x" * 5000)])
    out = ex.merge_thin_chapters([*thins, real], min_chars=1500)
    assert len(out) == 1
    assert [b.text for b in out[0].blocks[:3]] == ["t0", "t1", "t2"]


def test_tables_are_extracted_with_rows():
    tables = [b for c in _run("art-of-war") for b in c.blocks if b.kind == "table"]
    assert tables, "The Art of War contains tables"
    assert all(t.rows for t in tables)


def test_figures_are_extracted_from_an_illustrated_edition():
    figures = [b for c in _run("pride-and-prejudice") for b in c.blocks if b.kind == "figure"]
    assert len(figures) > 10
    assert all(f.src for f in figures)


def test_nested_text_is_not_read_twice():
    """A <p> inside a <blockquote> must produce one block, not two."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(
        "<body><blockquote><p>Only once.</p></blockquote></body>", "lxml"
    )
    blocks = [b for _, b in ex._walk_document(soup, [])]
    texts = [b.text for b in blocks]
    assert texts.count("Only once.") == 1, texts
