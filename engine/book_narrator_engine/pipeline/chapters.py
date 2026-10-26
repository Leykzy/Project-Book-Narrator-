"""Chapter detection.

A ladder: each rung is tried only when the one above finds nothing. The top rungs
are exact and free; only the bottom rung guesses, and when it does we record that
in the manifest so the UI can warn before a ten-hour listen.

  epub_spine     EPUB navigation document / TOC          exact
  pdf_toc        PDF outline bookmarks                   exact
  font_heuristic body font size vs heading font size     good
  layout_model   PP-StructureV3 title blocks (Stage 2b)  scanned pages, Phase 2
  fallback       fixed page spans                        never fails, never wrong-but-silent

Front matter is CLASSIFIED, never discarded. The Art of War has 24 spine items but
13 real chapters; the rest is Gutenberg boilerplate, a contents page and prefaces.
Dropping them would lose content you may want read aloud, so each chapter carries a
'kind' and the UI counts body chapters while still offering the prefaces.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import unquote

Method = Literal["epub_spine", "pdf_toc", "font_heuristic", "layout_model", "fallback"]
Kind = Literal["front_matter", "body", "back_matter"]

_ROMAN = r"(?:[IVXLCDM]+)"
_ORDINAL = (
    r"(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"eleventh|twelfth|thirteenth|fourteenth|fifteenth|sixteenth|seventeenth|"
    r"eighteenth|nineteenth|twentieth)"
)
_UNIT = r"(?:chapter|chap\.?|book|part|canto|section)"

_CHAPTER_PATTERNS = [
    # "CHAPTER IV.", "Book 2", and "CHAPTERXXVII." where the space was lost
    re.compile(r"^\s*" + _UNIT + r"\s*(?:\d+|" + _ROMAN + r")\b", re.I),
    # "THE FIRST BOOK", "HIS SECOND BOOK" - Meditations numbers its books in words
    re.compile(r"^\s*(?:the|his|her)?\s*" + _ORDINAL + r"\s+" + _UNIT + r"\b", re.I),
    # "BOOK THE FIRST"
    re.compile(r"^\s*" + _UNIT + r"\s+(?:the\s+)?" + _ORDINAL + r"\b", re.I),
    # bare "IX. Something" or "12 - Something"
    re.compile(r"^\s*(?:\d+|" + _ROMAN + r")\s*[.—:-]\s*\S", re.I),
]

# The same keyword, allowed to appear part-way through a title. Gutenberg's
# illustrated editions glue the caption of a nearby plate onto the TOC entry:
# "I hope Mr. Bingley will like it. CHAPTER II."
_CHAPTER_ANYWHERE = re.compile(_UNIT + r"\s*(?:\d+|" + _ROMAN + r")\b.*$", re.I)

_FRONT_HINTS = re.compile(
    r"^\s*(cover|title\s*page|contents|table\s+of\s+contents|copyright|dedication|"
    r"colophon|illustrations|list\s+of|frontispiece|half[-\s]?title|"
    r"transcriber|about\s+this)",
    re.I,
)
_BACK_HINTS = re.compile(
    r"^\s*(index|appendi(x|ces)|glossary|bibliograph|notes?$|footnotes?$|"
    r"endnotes?|colophon|licen[cs]e|the\s+full\s+project\s+gutenberg)",
    re.I,
)


@dataclass
class DetectedChapter:
    title: str
    kind: Kind = "body"
    href: str | None = None        # EPUB: document path
    fragment: str | None = None    # EPUB: anchor id within that document
    start_page: int | None = None  # PDF: 1-based
    end_page: int | None = None


@dataclass
class ChapterPlan:
    method: Method
    chapters: list[DetectedChapter] = field(default_factory=list)

    @property
    def body_count(self) -> int:
        return sum(1 for c in self.chapters if c.kind == "body")


def looks_like_chapter(title: str) -> bool:
    return any(p.match(title or "") for p in _CHAPTER_PATTERNS)


def clean_title(title: str) -> str:
    """Strip a caption an illustrated edition glued onto the front of a TOC entry.

    Only trims when the chapter keyword appears later in the string AND something
    precedes it, so an already-clean title is never touched.
    """
    t = (title or "").strip()
    if not t or looks_like_chapter(t):
        return t
    m = _CHAPTER_ANYWHERE.search(t)
    if m and m.start() > 0:
        return m.group(0).strip()
    return t


def classify(chapters: list[DetectedChapter]) -> list[DetectedChapter]:
    """Mark front and back matter around the run of real chapters.

    The reliable signal is a contiguous run of numbered chapter titles. When that run
    exists, anything before the first is front matter and anything after the last is
    back matter. When it does not - an essay collection, a book of letters - nothing
    is reclassified, because guessing would be worse than leaving it alone.
    """
    numbered = [i for i, c in enumerate(chapters) if looks_like_chapter(c.title)]
    if len(numbered) >= 3:
        first, last = numbered[0], numbered[-1]
        for i, c in enumerate(chapters):
            if i < first:
                c.kind = "front_matter"
            elif i > last:
                # Past the last numbered chapter: index, notes, licence. Nothing is
                # discarded, so an epilogue filed here is still listenable - it just
                # does not inflate the chapter count.
                c.kind = "back_matter"
            else:
                c.kind = "body"
        return chapters

    for c in chapters:
        if _FRONT_HINTS.match(c.title or ""):
            c.kind = "front_matter"
        elif _BACK_HINTS.match(c.title or ""):
            c.kind = "back_matter"
    return chapters


def _flatten_toc(toc) -> list[tuple[str, str]]:
    """ebooklib returns Links, or (Section, children) tuples, nested arbitrarily."""
    out: list[tuple[str, str]] = []

    def walk(node):
        if isinstance(node, (list, tuple)):
            if len(node) == 2 and not isinstance(node[0], (list, tuple)):
                head, children = node
                title = getattr(head, "title", None)
                href = getattr(head, "href", None)
                if title and href:
                    out.append((title.strip(), href))
                walk(children)
            else:
                for n in node:
                    walk(n)
            return
        title = getattr(node, "title", None)
        href = getattr(node, "href", None)
        if title and href:
            out.append((title.strip(), href))

    walk(toc)
    return out


def detect_epub(book) -> ChapterPlan:
    """Rung 1: the EPUB's own navigation. Exact when present."""
    chapters: list[DetectedChapter] = []
    seen: set[tuple[str, str]] = set()
    for title, href in _flatten_toc(book.toc):
        href = unquote(href)
        doc, _, frag = href.partition("#")
        key = (doc, frag)
        if key in seen:
            continue
        seen.add(key)
        chapters.append(
            DetectedChapter(title=clean_title(title), href=doc, fragment=frag or None)
        )
    if not chapters:
        return ChapterPlan(method="fallback")
    return ChapterPlan(method="epub_spine", chapters=classify(chapters))


def detect_pdf_toc(doc) -> ChapterPlan:
    """Rung 2: PDF outline bookmarks. Exact when the publisher bothered."""
    toc = doc.get_toc()  # [[level, title, page], ...]
    if not toc:
        return ChapterPlan(method="fallback")
    top = [t for t in toc if t[0] == 1] or toc

    # A PDF outline can point backwards. Atomic Habits lists pages 2, 3, 5, 2, 15 -
    # the Introduction's destination resolves to page 2, behind the Epigraph at 5.
    #
    # Two different repairs are needed, and conflating them loses a chapter:
    #
    #   raw page < previous  -> the destination is broken. The entry still comes
    #                           after its predecessor in the outline, so give it the
    #                           next page rather than colliding with it. Clamping to
    #                           'previous' instead would make the Introduction share
    #                           page 5 with the Epigraph, and the merge below would
    #                           then silently swallow ten pages of Introduction.
    #
    #   raw page == previous -> genuinely the same page: a part title and its
    #                           subtitle. Left equal so the merge collapses them.
    chapters: list[DetectedChapter] = []
    prev = 0
    for i, t in enumerate(top):
        raw = max(1, int(t[2]))
        start = raw if raw >= prev else prev + 1
        prev = start
        chapters.append(
            DetectedChapter(title=clean_title(t[1]) or f"Chapter {i + 1}", start_page=start)
        )

    # Two entries on the same page are one chapter split by a part heading and its
    # subtitle. Keep the first title; a zero-page chapter would otherwise produce an
    # empty audio file.
    merged: list[DetectedChapter] = []
    for c in chapters:
        if merged and merged[-1].start_page == c.start_page:
            continue
        merged.append(c)

    for a, b in zip(merged, merged[1:]):
        a.end_page = max(a.start_page, b.start_page - 1)
    merged[-1].end_page = max(merged[-1].start_page, doc.page_count)
    return ChapterPlan(method="pdf_toc", chapters=classify(merged))


def fallback(page_count: int, pages_per_chapter: int = 20) -> ChapterPlan:
    """Last rung. Never fails, and is honest that it guessed."""
    chapters = []
    for start in range(1, max(page_count, 1) + 1, pages_per_chapter):
        end = min(start + pages_per_chapter - 1, page_count)
        chapters.append(
            DetectedChapter(title=f"Pages {start}–{end}", start_page=start, end_page=end)
        )
    return ChapterPlan(method="fallback", chapters=chapters)
