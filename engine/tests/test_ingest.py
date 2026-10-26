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
