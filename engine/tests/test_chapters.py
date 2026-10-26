"""Chapter detection, checked against the real sample books.

Every expected count here was verified by hand against the actual book, not copied
from whatever the code happened to print.
"""
import warnings
from pathlib import Path

import pymupdf
import pytest
from ebooklib import epub

from book_narrator_engine.pipeline import chapters as ch

warnings.filterwarnings("ignore")

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample corpus not present")


# ----------------------------------------------------------------- title matching


@pytest.mark.parametrize(
    "title",
    [
        "CHAPTER IV.",
        "Chapter I.",
        "CHAPTERXXVII.",      # Pride and Prejudice loses the space
        "BOOK II.",
        "Chapter 12",
        "THE FIRST BOOK",     # Meditations numbers its books in words
        "HIS SECOND BOOK",
        "IX. The Army on the March",
    ],
)
def test_recognises_chapter_titles(title):
    assert ch.looks_like_chapter(title)


@pytest.mark.parametrize(
    "title", ["Contents", "Preface by Lionel Giles", "INDEX.", "Bibliography", ""]
)
def test_does_not_mistake_front_matter_for_a_chapter(title):
    assert not ch.looks_like_chapter(title)


def test_strips_illustration_caption_from_title():
    assert ch.clean_title("I hope Mr. Bingley will like it. CHAPTER II.") == "CHAPTER II."


def test_leaves_a_clean_title_alone():
    assert ch.clean_title("CHAPTER III. ATTACK BY STRATAGEM") == "CHAPTER III. ATTACK BY STRATAGEM"


def test_does_not_trim_a_title_with_no_chapter_keyword():
    assert ch.clean_title("Preface by Lionel Giles") == "Preface by Lionel Giles"


# ------------------------------------------------------------------ real books


@pytest.mark.parametrize(
    "stem,expected_body",
    [
        ("art-of-war", 13),           # matches the chapter count in the UI designs
        ("origin-of-species", 14),
        ("the-republic", 10),         # Books I-X
        ("pride-and-prejudice", 61),
    ],
)
def test_epub_body_chapter_count(stem, expected_body):
    plan = ch.detect_epub(epub.read_epub(str(SAMPLES / "epub" / f"{stem}.epub")))
    assert plan.method == "epub_spine"
    assert plan.body_count == expected_body


def test_front_and_back_matter_are_kept_not_discarded():
    """Gutenberg boilerplate is classified, never dropped - it is still listenable."""
    plan = ch.detect_epub(epub.read_epub(str(SAMPLES / "epub" / "art-of-war.epub")))
    kinds = {c.kind for c in plan.chapters}
    assert kinds == {"front_matter", "body", "back_matter"}
    assert len(plan.chapters) > plan.body_count


def test_pdf_toc_ranges_are_always_valid():
    """Atomic Habits' outline points backwards; ranges must still come out sane."""
    with pymupdf.open(str(SAMPLES / "pdf_digital" / "atomic-habits.pdf")) as doc:
        plan = ch.detect_pdf_toc(doc)
        assert plan.method == "pdf_toc"
        for c in plan.chapters:
            assert c.start_page >= 1
            assert c.end_page >= c.start_page, f"{c.title}: {c.start_page}-{c.end_page}"
        starts = [c.start_page for c in plan.chapters]
        assert starts == sorted(starts), "start pages must be non-decreasing"
        assert len(set(starts)) == len(starts), "no two chapters may start on one page"


def test_backwards_outline_pointer_does_not_swallow_a_chapter():
    """Atomic Habits' Introduction points to page 2, behind the Epigraph at page 5.

    Repairing that by clamping it to page 5 would collide with the Epigraph, and the
    same-page merge would then discard ten pages of Introduction. It must survive as
    its own chapter.
    """
    with pymupdf.open(str(SAMPLES / "pdf_digital" / "atomic-habits.pdf")) as doc:
        titles = [c.title for c in ch.detect_pdf_toc(doc).chapters]
    assert any(t.startswith("Introduction") for t in titles), titles
    assert any(t == "Epigraph" for t in titles), titles


def test_same_page_entries_still_merge():
    """A part title and its subtitle genuinely share a page and must collapse to one."""
    with pymupdf.open(str(SAMPLES / "pdf_digital" / "atomic-habits.pdf")) as doc:
        chapters = ch.detect_pdf_toc(doc).chapters
    titles = [c.title for c in chapters]
    assert "The Fundamentals" in titles
    assert "Why Tiny Changes Make a Big Difference" not in titles, (
        "the part subtitle should have merged into the part title"
    )


def test_pdf_without_outline_falls_back_and_says_so():
    with pymupdf.open(str(SAMPLES / "pdf_digital" / "compiler-construction.pdf")) as doc:
        assert ch.detect_pdf_toc(doc).method == "fallback"


def test_fallback_covers_every_page_exactly_once():
    plan = ch.fallback(page_count=55, pages_per_chapter=20)
    assert plan.method == "fallback"
    covered = [p for c in plan.chapters for p in range(c.start_page, c.end_page + 1)]
    assert covered == list(range(1, 56))


def test_fallback_handles_a_single_page():
    plan = ch.fallback(page_count=1)
    assert len(plan.chapters) == 1
    assert (plan.chapters[0].start_page, plan.chapters[0].end_page) == (1, 1)
