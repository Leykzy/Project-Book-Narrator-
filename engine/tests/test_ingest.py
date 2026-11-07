"""Stage 1: format detection, book identity, and per-page routing."""
import json
import warnings
from pathlib import Path

import pymupdf
import pytest

from book_narrator_engine.pipeline import ingest as ing

warnings.filterwarnings("ignore")

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample corpus not present")

EPUB = SAMPLES / "epub" / "art-of-war.epub"
DIGITAL_PDF = SAMPLES / "pdf_digital" / "atomic-habits.pdf"
SCANNED_PDF = SAMPLES / "pdf_scanned" / "scanned-no-text-layer.pdf"
COMPILER_PDF = SAMPLES / "pdf_digital" / "compiler-construction.pdf"


def test_detects_formats():
    assert ing.detect_format(EPUB) == "epub"
    assert ing.detect_format(DIGITAL_PDF) == "pdf"


def test_book_id_is_stable_and_content_addressed():
    first = ing.compute_book_id(EPUB)
    assert first == ing.compute_book_id(EPUB), "same file must give the same id"
    assert len(first) == 64 and first == first.lower()
    assert first != ing.compute_book_id(DIGITAL_PDF)


def test_garbage_ratio_flags_a_broken_text_layer():
    assert ing._garbage_ratio("perfectly ordinary text") == 0.0
    assert ing._garbage_ratio("\x00\x01\x02\x03") == 1.0
    assert ing._garbage_ratio("") == 0.0


def test_scanned_page_routes_to_ocr():
    with pymupdf.open(SCANNED_PDF) as doc:
        assert ing.route_page(doc[0]).route == "ocr"


def test_real_word_count_ignores_stray_glyphs():
    # "be" is two letters; the pattern wants three, so short words do not count.
    assert ing.real_word_count("the general must be wise") == 4
    assert ing.real_word_count("a \x05 b \x06 1 2 3") == 0
    assert ing.real_word_count("") == 0


def test_broken_font_encoding_does_not_trigger_ocr():
    """A LaTeX deck sets BNF brackets in a maths font with no Unicode mapping.

    They extract as C0 control codes, so the page reads ~13% "garbage" - but every
    actual word comes through perfectly. OCR would be slower AND worse than the
    text already in the file, so what decides it is how much prose survived.
    """
    with pymupdf.open(COMPILER_PDF) as doc:
        decision = ing.route_page(doc[16])  # p17: 33 real words, 13% control codes
        assert decision.garbage_ratio > ing.MAX_GARBAGE
        assert decision.route == "extract", decision.reason
        assert "readable words" in decision.reason


def test_a_diagram_page_with_no_prose_still_goes_to_ocr():
    """The same book's diagram pages keep only a handful of words - those do need OCR."""
    with pymupdf.open(COMPILER_PDF) as doc:
        decision = ing.route_page(doc[29])  # p30: 4 real words
        assert decision.route == "ocr", decision.reason


def test_the_word_test_only_applies_when_the_layer_looks_broken():
    """A clean page with few words - a part divider - must not be sent to OCR."""
    with pymupdf.open(DIGITAL_PDF) as doc:
        decision = ing.route_page(doc[50])  # 'THE 1ST LAW / Make It Obvious'
        assert decision.garbage_ratio == 0.0
        assert ing.real_word_count(doc[50].get_text()) < ing.MIN_REAL_WORDS
        assert decision.route == "extract"


def test_short_but_clean_page_is_extracted_not_ocred():
    """A part divider has little text, but its text layer is perfect.

    Sending it to OCR would be slower AND produce a worse result than the text
    already sitting in the file.
    """
    with pymupdf.open(DIGITAL_PDF) as doc:
        page = doc[50]  # 'THE 1ST LAW / Make It Obvious'
        decision = ing.route_page(page)
        assert decision.chars < ing.MIN_CHARS
        assert decision.route == "extract"


def test_mixed_book_is_routed_per_page_not_per_document(tmp_path):
    """Atomic Habits is mostly digital with a scanned cover - both must be seen."""
    result = ing.ingest(DIGITAL_PDF, tmp_path)
    assert result.format == "pdf"
    assert len(result.pages) == 256
    assert result.extract_pages > 200, "most pages have a usable text layer"
    assert result.ocr_pages >= 1, "the image cover must be routed to OCR"
    assert result.extract_pages + result.ocr_pages + result.blank_pages == len(result.pages)


def test_epub_routes_no_pages_at_all(tmp_path):
    """EPUB is always text. There is nothing to route and never any OCR."""
    result = ing.ingest(EPUB, tmp_path)
    assert result.format == "epub"
    assert result.pages == []
    assert result.ocr_pages == 0


def test_writes_pages_json_into_the_work_directory(tmp_path):
    result = ing.ingest(SCANNED_PDF, tmp_path)
    written = tmp_path / result.book_id / "pages.json"
    assert written.is_file()
    data = json.loads(written.read_text(encoding="utf-8"))
    assert data["book_id"] == result.book_id
    assert data["format"] == "pdf"
    assert data["summary"]["ocr"] == 1
    assert data["pages"][0]["route"] == "ocr"
    assert "reason" in data["pages"][0], "every decision records why it was made"


def test_rejects_an_unsupported_file(tmp_path):
    junk = tmp_path / "notes.txt"
    junk.write_text("not a book")
    with pytest.raises(ValueError):
        ing.detect_format(junk)


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        ing.ingest(tmp_path / "nope.epub", tmp_path)
