"""Stage 2a for digital PDFs: furniture removal, rotation, reading order."""
import json
import re
import warnings
from functools import lru_cache
from pathlib import Path

import pymupdf
import pytest
from jsonschema import Draft202012Validator

from book_narrator_engine.pipeline import chapters as ch
from book_narrator_engine.pipeline import extract_pdf as epdf
from book_narrator_engine.pipeline import segment as sg

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "samples"
SCHEMA = json.loads(
    (ROOT / "shared" / "schemas" / "chapter.schema.json").read_text(encoding="utf-8")
)
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample corpus not present")

HABITS = SAMPLES / "pdf_digital" / "atomic-habits.pdf"
COMPILER = SAMPLES / "pdf_digital" / "compiler-construction.pdf"
MIXED = SAMPLES / "pdf_scanned" / "mixed-digital-scanned.pdf"


def _plan(path):
    with pymupdf.open(str(path)) as doc:
        plan = ch.detect_pdf_toc(doc)
        if plan.method == "fallback":
            plan = ch.fallback(doc.page_count)
        return plan


@lru_cache(maxsize=None)
def _chapters(path):
    """Cached, and with table detection off.

    Table finding is ~500ms a page against ~12ms for everything else, so leaving it
    on made this suite take seven minutes. None of the tests below are about tables;
    the one that is turns it back on explicitly, against the 14-page file.
    """
    return sg.segment_book(epdf.extract_pdf(path, _plan(path), detect_tables=False))


@lru_cache(maxsize=None)
def _sentences(path):
    return tuple(
        s.text
        for c in _chapters(path)
        for b in c.blocks
        if hasattr(b, "sentences")
        for s in b.sentences
    )


# --------------------------------------------------------------- furniture


def test_detects_a_templated_footer():
    """'Page 2 of 14' varies only in its numbers; the constant part is the giveaway."""
    with pymupdf.open(str(MIXED)) as doc:
        found = epdf.detect_furniture(doc, list(range(doc.page_count)))
    assert ("bottom", "page # of #") in found


def test_detects_a_bare_page_number():
    with pymupdf.open(str(COMPILER)) as doc:
        found = epdf.detect_furniture(doc, list(range(doc.page_count)))
    assert any(text == "#" for _, text in found)


def test_reports_no_furniture_when_a_book_has_none():
    """Atomic Habits prints no running heads. Inventing some would delete real text."""
    with pymupdf.open(str(HABITS)) as doc:
        assert epdf.detect_furniture(doc, list(range(doc.page_count))) == set()


def test_normalisation_collapses_only_the_varying_part():
    assert epdf._normalise_for_repeat("Page 2 of 14") == "page # of #"
    assert epdf._normalise_for_repeat("Page 3 of 14") == "page # of #"
    assert epdf._normalise_for_repeat("  47 ") == "#"


def test_furniture_needs_a_steady_position():
    """Repetition alone is not enough - real furniture does not wander up the page."""
    assert epdf.MAX_POSITION_SPREAD > 0


def _page(*items, height=540.0):
    """items: (text, y) pairs."""
    return (
        [epdf._Line(text=t, size=12.0, y0=y, x0=10.0, bbox=(10.0, y, 200.0, y + 12))
         for t, y in items],
        height,
    )


def test_one_stray_occurrence_does_not_defeat_furniture_detection():
    """A logo appeared 12 times at y=4.8-9.0 with a single stray at y=57.

    Judging consistency by standard deviation let that one outlier push the spread
    to 13.8, just past the limit, so NOTHING was removed and the logo was read
    aloud on every page. Agreement is measured against the median instead, so the
    outlier simply does not count.
    """
    ys = [4.8, 6.0, 6.0, 6.6, 6.6, 7.2, 7.2, 7.8, 9.0, 9.0, 9.0, 57.0]
    pages = {i: _page(("ACME LOGO", y)) for i, y in enumerate(ys)}
    pages.update({100 + i: _page(("unique body text %d" % i, 250.0)) for i in range(9)})
    assert ("top", "acme logo") in epdf.furniture_from_lines(pages)


def test_text_that_genuinely_wanders_is_not_furniture():
    """Content that merely recurs, at a different height each time, is not furniture."""
    pages = {
        i: _page(("a recurring phrase", 20.0 + i * 25))
        for i in range(10)
    }
    assert epdf.furniture_from_lines(pages) == set()


def test_ocr_body_size_uses_the_median_not_the_mode():
    """OCR box heights are noisy, because a line's height depends on whether it
    happens to contain an ascender or a descender. That skews the distribution
    right and drags the mode below the real centre, so measuring headings against
    the mode turned half of a scanned document into headings.
    """
    # Right-skewed, as real OCR output is: a cluster of body lines plus a few tall.
    heights = [14.4] * 6 + [16.0, 16.8, 17.2, 18.0] + [40.0, 60.0]
    lines = [
        epdf._Line(text="some body text", size=h, y0=i * 20.0, x0=10.0,
                   bbox=(10.0, i * 20.0, 200.0, i * 20.0 + h))
        for i, h in enumerate(heights)
    ]
    mode = epdf._modal_size(lines)
    median = epdf._ocr_body_size(lines)
    assert mode == 14.4
    assert median > mode, "the mode sits below the real centre on skewed OCR heights"

    # What matters is the consequence: fewer lines are mistaken for headings.
    def headings(base):
        return [l.size for l in lines if l.size >= base * epdf.HEADING_RATIO]

    assert len(headings(median)) < len(headings(mode))
    assert 40.0 in headings(median) and 60.0 in headings(median), "real headings kept"
    assert 14.4 not in headings(median), "body text is not a heading"


def test_ocr_body_size_survives_an_empty_page():
    assert epdf._ocr_body_size([], fallback=11.0) == 11.0


def test_furniture_detection_works_from_ocr_lines():
    """The detector used to read the digital text layer, which a scanned page has
    none of - so running heads were never removed from a scanned book at all."""
    pages = {i: _page(("MY QUEEN.", 30.0), ("body text here", 250.0)) for i in range(12)}
    assert ("top", "my queen.") in epdf.furniture_from_lines(pages)


@pytest.mark.parametrize("path", [HABITS, COMPILER, MIXED])
def test_no_page_numbers_survive_into_spoken_text(path):
    """A page number read aloud mid-chapter is the thing this stage exists to stop."""
    for text in _sentences(path):
        stripped = text.strip()
        assert not re.fullmatch(r"\d{1,4}\.?", stripped), f"bare number survived: {stripped!r}"
        assert not re.match(r"^Page \d+ of \d+$", stripped), stripped


# --------------------------------------------------------------- rotation


def test_rotated_pages_are_read_in_visual_order():
    """Every page of the Compiler Construction deck carries /Rotate 90.

    Read in raw coordinates the page comes out sideways, interleaving unrelated
    lines into nonsense. The title must come first.
    """
    with pymupdf.open(str(COMPILER)) as doc:
        page = doc[62]
        assert page.rotation == 90, "fixture assumption: this page is rotated"
        lines = epdf._page_lines(page)
        ordered = epdf._reading_order(lines, page.rect.width)
        assert ordered[0].text == "Scanning vs. parsing"
        assert ordered[1].text == "Where do we draw the line?"


def test_line_boxes_fit_inside_the_visual_page():
    """If rotation were ignored, boxes would run past the visible page height."""
    with pymupdf.open(str(COMPILER)) as doc:
        page = doc[62]
        for line in epdf._page_lines(page):
            assert line.bbox[3] <= page.rect.height + 1, line.text[:40]
            assert line.bbox[2] <= page.rect.width + 1, line.text[:40]


# ------------------------------------------------------------ reading order


def test_single_column_page_sorts_top_to_bottom():
    with pymupdf.open(str(HABITS)) as doc:
        page = doc[40]
        lines = epdf._page_lines(page)
        assert epdf.find_gutter(lines, page.rect.width) is None
        ordered = epdf._reading_order(lines, page.rect.width)
        ys = [round(l.y0) for l in ordered]
        assert ys == sorted(ys)


def test_gutter_is_not_found_in_a_margin():
    """Blank margins down either side must never be mistaken for a column gutter."""
    line = epdf._Line(text="x", size=12, y0=100, x0=300, bbox=(300, 100, 500, 112))
    assert epdf.find_gutter([line] * 8, 800) is None


# ------------------------------------------------------------- integration


@pytest.mark.parametrize("path", [HABITS, COMPILER, MIXED])
def test_output_validates_against_the_shared_schema(path):
    validator = Draft202012Validator(SCHEMA)
    for chapter in _chapters(path):
        doc = json.loads(chapter.model_dump_json(exclude_none=True))
        errors = list(validator.iter_errors(doc))
        assert not errors, f"{chapter.id}: " + "; ".join(e.message for e in errors[:3])


def test_pdf_chapter_titles_come_from_the_outline():
    titles = [c.title for c in _chapters(HABITS)]
    assert any(t.startswith("Introduction") for t in titles)
    assert any("Surprising Power of Atomic Habits" in t for t in titles)
    assert any(t.startswith("Conclusion") for t in titles)


def test_merged_front_matter_keeps_a_real_title():
    """Deriving the title from the first heading produced 'Ebook ISBN 9780735211308'."""
    titles = [c.title for c in _chapters(HABITS)]
    assert not any(t.startswith("Ebook ISBN") for t in titles), titles[:3]


def test_headings_are_separated_from_body_text():
    kinds = {b.type for c in _chapters(HABITS) for b in c.blocks}
    assert "heading" in kinds and "paragraph" in kinds


def test_tables_are_found_when_detection_is_enabled():
    """Run against the 14-page file so the cost stays bearable.

    A pre-filter that skipped pages drawing few vector graphics was tried and
    removed: ten of the eleven table pages in Compiler Construction draw nothing at
    all, because PyMuPDF also finds tables by aligning bare text. This test exists
    so that any future shortcut has to prove it still finds these.
    """
    chapters = sg.segment_book(epdf.extract_pdf(MIXED, _plan(MIXED), detect_tables=True))
    tables = [b for c in chapters for b in c.blocks if b.type == "table"]
    assert len(tables) == 2
    for table in tables:
        assert table.rows
        for row in table.rows:
            assert row.id.startswith("s")
            assert row.text.startswith("Row ")


def test_table_detection_can_be_turned_off():
    chapters = sg.segment_book(epdf.extract_pdf(MIXED, _plan(MIXED), detect_tables=False))
    assert not [b for c in chapters for b in c.blocks if b.type == "table"]


# ---- diagram labels are not prose ---------------------------------------


def _page_with(doc, *, image: bool, text_at):
    """A page carrying either an embedded bitmap or vector strokes."""
    import io

    page = doc.new_page(width=400, height=400)
    box = pymupdf.Rect(80, 80, 320, 320)
    if image:
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (240, 240), (200, 200, 200)).save(buf, format="PNG")
        page.insert_image(box, stream=buf.getvalue())
    else:
        page.draw_rect(box, color=(0, 0, 0), width=1)
    for point, words in text_at:
        page.insert_text(point, words, fontsize=11)
    return page


def test_labels_drawn_over_an_embedded_image_are_not_read_as_prose(tmp_path):
    """A slide's diagram labels were being spoken as a sentence.

    "back code end end errors Implications: intermediate representation..."
    is what the listener actually heard before this.
    """
    doc = pymupdf.open()
    _page_with(
        doc,
        image=True,
        text_at=[((150, 200), "front end"), ((40, 370), "Real prose below.")],
    )
    path = tmp_path / "slide.pdf"
    doc.save(str(path))
    doc.close()

    with pymupdf.open(str(path)) as d:
        zones = epdf.figure_label_zones(d[0])
        lines = epdf._page_lines(d[0])
        dropped = [
            line.text
            for line in lines
            if epdf._is_figure_label(line, zones)
        ]
    assert "front end" in dropped
    assert "Real prose below." not in dropped


def test_vector_rules_never_delete_text(tmp_path):
    """The regression this nearly shipped with.

    `get_drawings` reports rules, underlines, table borders and
    contents-page dotted leaders exactly like a diagram, and clusters of
    them sprawl across body text. Deleting on that basis removed the last
    line of real paragraphs from Atomic Habits — "that will define your
    future self." — and the entries off its contents page. Only embedded
    IMAGES may delete text.
    """
    doc = pymupdf.open()
    _page_with(
        doc,
        image=False,
        text_at=[((150, 200), "inside the box"), ((40, 370), "below it")],
    )
    path = tmp_path / "ruled.pdf"
    doc.save(str(path))
    doc.close()

    with pymupdf.open(str(path)) as d:
        zones = epdf.figure_label_zones(d[0])
        lines = epdf._page_lines(d[0])
        dropped = [
            line.text
            for line in lines
            if epdf._is_figure_label(line, zones)
        ]
    assert dropped == [], "vector artwork must never cost a line of text"


def test_a_long_line_inside_a_figure_is_kept(tmp_path):
    """Prose the layout wrapped around a picture is still prose."""
    doc = pymupdf.open()
    sentence = (
        "This is a full sentence of real prose that happens to sit within "
        "the bounds of the picture on this page."
    )
    _page_with(doc, image=True, text_at=[((90, 200), sentence)])
    path = tmp_path / "wrapped.pdf"
    doc.save(str(path))
    doc.close()

    with pymupdf.open(str(path)) as d:
        zones = epdf.figure_label_zones(d[0])
        for line in epdf._page_lines(d[0]):
            if len(line.text) > epdf.LABEL_MAX_CHARS:
                assert not epdf._is_figure_label(line, zones)
