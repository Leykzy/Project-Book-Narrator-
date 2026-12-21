"""Stage 1: Ingest & Route.

Works out what the file is, gives it a stable identity, and - for PDFs - decides
page by page whether the text layer is usable or the page needs OCR.

The per-page decision matters more than it sounds. Real books are mixed: Atomic
Habits is 241 digital pages with 15 scanned ones in the same file. A single
whole-document "is this a scan?" check gets that book wrong either way.

Output: work/<book_id>/pages.json
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pymupdf

# Project Gutenberg qualifies an author with dates: "active 6th century B.C.
# Sunzi", "Austen, Jane, 1775-1817". A cover wants the name.
# Greedy: "active 6th century B.C. Sunzi" has to lose everything up to the
# LAST date word, not stop at "century".
_AUTHOR_ACTIVE = re.compile(
    r"^\s*(?:active|fl\.?|flourished)\s+.*\b(?:B\.?\s?C\.?(?:E\.?)?|A\.?\s?D\.?|"
    r"C\.?E\.?|century|\d{3,4})\s+",
    re.I,
)
# A trailing comma-separated part with a digit in it is dates: ", 1775-1817",
# ", 427? BCE-347? BCE".
_AUTHOR_DATES = re.compile(r",[^,]*\d[^,]*$")


def _tidy_author(name: str) -> str | None:
    name = _AUTHOR_DATES.sub("", _AUTHOR_ACTIVE.sub("", name or "")).strip(" ,;")
    # "Austen, Jane" is a catalogue sort form; a cover says "Jane Austen".
    if name.count(",") == 1:
        last, first = (part.strip() for part in name.split(","))
        if last and first:
            name = f"{first} {last}"
    return name or None


def read_author(source: Path, fmt: str) -> str | None:
    """The author named in the book's own metadata, or None.

    Never guessed from the text: a wrong name on the cover is worse than none.
    """
    names: list[str] = []
    try:
        if fmt == "epub":
            from ebooklib import epub

            book = epub.read_epub(str(source))
            names = [n for n, _ in book.get_metadata("DC", "creator")]
        else:
            with pymupdf.open(str(source)) as doc:
                names = [(doc.metadata or {}).get("author") or ""]
    except Exception:
        return None
    tidy = [t for t in (_tidy_author(n) for n in names) if t]
    return " & ".join(dict.fromkeys(tidy)) or None

Format = Literal["epub", "pdf", "images"]
Route = Literal["extract", "ocr", "blank"]

# A page needs at least this much clean text before we trust its text layer.
MIN_CHARS = 50
# Above this share of unprintable characters, the layer is suspect.
MAX_GARBAGE = 0.10
# ...but suspect is not the same as useless. A LaTeX deck sets its BNF brackets in
# a maths font whose encoding was never mapped to Unicode, so they extract as C0
# control codes while every actual WORD comes through perfectly. Such a page reads
# 13% "garbage" and is still the best text we will ever get for it - OCR would be
# slower and worse. So when the garbage ratio trips, the deciding question is how
# much real prose survived.
#
# Calibrated on Compiler Construction: pages that are genuinely only diagrams keep
# 1, 4 and 7 real words; pages that merely lost their notation keep 33, 34, 40 and
# 49. The gap is wide, and 15 sits in it.
MIN_REAL_WORDS = 15
# An image covering this much of the page means the page is probably a scan.
IMAGE_COVERAGE = 0.50

# Three or more letters in a row - enough to be a word rather than a stray glyph.
_REAL_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


@dataclass(frozen=True)
class PageRoute:
    page: int           # 1-based
    route: Route
    chars: int
    garbage_ratio: float
    image_coverage: float
    reason: str

    def as_dict(self) -> dict:
        return {
            "page": self.page,
            "route": self.route,
            "chars": self.chars,
            "garbage_ratio": round(self.garbage_ratio, 4),
            "image_coverage": round(self.image_coverage, 4),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class IngestResult:
    book_id: str
    source_path: Path
    format: Format
    pages: list[PageRoute]

    @property
    def ocr_pages(self) -> int:
        return sum(1 for p in self.pages if p.route == "ocr")

    @property
    def extract_pages(self) -> int:
        return sum(1 for p in self.pages if p.route == "extract")

    @property
    def blank_pages(self) -> int:
        return sum(1 for p in self.pages if p.route == "blank")


def compute_book_id(path: Path) -> str:
    """SHA-256 of the file. The same book imported twice is the same book."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def detect_format(path: Path) -> Format:
    suffix = path.suffix.lower()
    if suffix == ".epub":
        return "epub"
    if suffix in IMAGE_SUFFIXES:
        return "images"
    if suffix == ".pdf":
        return "pdf"
    # Trust content over extension: EPUB and PDF both have recognisable magic.
    head = path.read_bytes()[:4] if path.is_file() else b""
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK"):
        return "epub"
    raise ValueError(f"Unsupported file type: {path.name}")


def _garbage_ratio(text: str) -> float:
    """Share of characters that are neither printable nor whitespace.

    A PDF with a broken embedded font decodes to control characters and private-use
    codepoints - plenty of 'text', none of it readable. Counting characters alone
    would wave those pages through.
    """
    if not text:
        return 0.0
    bad = sum(1 for ch in text if not (ch.isprintable() or ch.isspace()))
    return bad / len(text)


def _image_coverage(page: pymupdf.Page) -> float:
    """Largest single image as a share of page area."""
    page_area = abs(page.rect.get_area())
    if page_area <= 0:
        return 0.0
    largest = 0.0
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        largest = max(largest, abs(rect.get_area()))
    return min(largest / page_area, 1.0)


def real_word_count(text: str) -> int:
    """Runs of three or more letters - a proxy for how much prose survived."""
    return len(_REAL_WORD.findall(text or ""))


def route_page(page: pymupdf.Page) -> PageRoute:
    text = page.get_text().strip()
    chars = len(text)
    garbage = _garbage_ratio(text)
    coverage = _image_coverage(page)
    n = page.number + 1

    def route(r: Route, why: str) -> PageRoute:
        return PageRoute(n, r, chars, garbage, coverage, why)

    if garbage > MAX_GARBAGE:
        words = real_word_count(text)
        if words >= MIN_REAL_WORDS:
            return route(
                "extract",
                f"{words} readable words despite {garbage:.0%} broken glyphs",
            )
        return route(
            "ocr", f"text layer {garbage:.0%} unreadable, only {words} readable words"
        )
    if chars >= MIN_CHARS:
        return route("extract", "usable text layer")
    # Little or no text. Either a scan, or a genuinely near-empty page.
    if coverage >= IMAGE_COVERAGE:
        return route("ocr", f"no text layer, image covers {coverage:.0%} of page")
    if chars == 0:
        return route("blank", "no text and no page-sized image")
    return route("extract", f"short page, only {chars} chars, but text is clean")


def ingest(source: Path, work_root: Path) -> IngestResult:
    """Identify and route one book. Writes work/<book_id>/pages.json."""
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(source)

    fmt = detect_format(source)
    book_id = compute_book_id(source)

    pages: list[PageRoute] = []
    if fmt == "pdf":
        with pymupdf.open(source) as doc:
            pages = [route_page(p) for p in doc]
    elif fmt == "images":
        pages = [PageRoute(1, "ocr", 0, 0.0, 1.0, "image file, always OCR")]
    # EPUB has no pages and never needs OCR, so it routes nothing.

    result = IngestResult(book_id, source, fmt, pages)

    work_dir = work_root / book_id
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "pages.json").write_text(
        json.dumps(
            {
                "book_id": book_id,
                "source": source.name,
                "format": fmt,
                "page_count": len(pages),
                "summary": {
                    "extract": result.extract_pages,
                    "ocr": result.ocr_pages,
                    "blank": result.blank_pages,
                },
                "pages": [p.as_dict() for p in pages],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return result
