"""Stage 2a: Extract (digital sources).

Turns an EPUB into ordered chapters of raw blocks. Sentences and ids come later,
in Stage 3 - this stage is only concerned with *what* the content is and *which
chapter* it belongs to.

Chapter boundaries usually sit INSIDE a document, not between documents. The TOC
points at anchors (`...h-2.xhtml#pgepubid00006`), and one document can hold several
of them - Meditations keeps all of Book One behind three separate anchors. So the
document is walked in order and split at each anchor the chapter plan asked for.

Output: a list of RawChapter, ready for Stage 3.
"""
from __future__ import annotations

import posixpath
import warnings
from dataclasses import dataclass, field
from typing import Literal

import ebooklib
from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from ebooklib import epub


def _soup(markup: bytes | str) -> BeautifulSoup:
    """Parse EPUB content as HTML, on purpose.

    EPUB content is XHTML, so bs4 advises the XML parser. The HTML parser is the
    better choice here: it ignores the xmlns declaration, which keeps plain
    find("body") and find_all("p") working, and it tolerates the malformed markup
    real EPUBs contain. We only read p / h1-h6 / table / img, where the distinction
    does not matter - so the advisory warning is suppressed at the call site rather
    than globally, which keeps it suppressed under pytest too.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        return BeautifulSoup(markup, "lxml")

from .chapters import ChapterPlan, DetectedChapter, Kind

RawKind = Literal["heading", "paragraph", "table", "figure"]

# Elements that carry content we care about. Anything else is layout.
_BLOCK_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "table", "blockquote", "li", "img"}
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}

# A chapter holding less than this much text is not a chapter. It is a title page, a
# part divider, or a heading the TOC listed separately from its own body.
#
# The figure is calibrated against the sample corpus rather than guessed. The
# smallest genuine body chapter across all five books is 3,922 characters (Pride and
# Prejudice, chapter XII). The artefacts in Meditations are 14 and 774. 1500 sits in
# the gap with roughly 2x margin either side.
#
# Getting this wrong is not destructive: a merged chapter keeps all of its text, so
# the cost is an inaccurate chapter count, never missing audio.
MIN_CHAPTER_CHARS = 1500


@dataclass
class RawBlock:
    kind: RawKind
    text: str = ""
    level: int = 1                                  # headings
    header: list[str] = field(default_factory=list)  # tables
    rows: list[list[str]] = field(default_factory=list)
    src: str | None = None                           # figures
    caption: str | None = None
    #: Where the figure was on the page, for PDFs. Stage 4 needs this to crop
    #: the image out again; EPUB figures carry `src` instead and leave these
    #: None, which is also what the chapter schema says ("Absent for EPUB").
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None

    @property
    def char_count(self) -> int:
        if self.kind == "table":
            return sum(len(c) for r in self.rows for c in r)
        return len(self.text)


@dataclass
class RawChapter:
    title: str
    kind: Kind
    blocks: list[RawBlock] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(b.char_count for b in self.blocks)


def _norm(href: str) -> str:
    """EPUB hrefs are relative to wherever the nav document sits; compare basenames."""
    return posixpath.basename((href or "").split("#")[0]).lower()


def _text_of(tag: Tag) -> str:
    """Readable text, with the soft line breaks that verse and addresses rely on."""
    for br in tag.find_all("br"):
        br.replace_with("\n")
    return " ".join(tag.get_text(" ", strip=True).split())


def _table_block(tag: Tag) -> RawBlock | None:
    rows: list[list[str]] = []
    for tr in tag.find_all("tr"):
        cells = [" ".join(td.get_text(" ", strip=True).split())
                 for td in tr.find_all(["td", "th"])]
        if any(cells):
            rows.append(cells)
    if not rows:
        return None
    # A header row is one made entirely of <th>, or the first row when the table has
    # more than one. Guessing wrong only affects how rows are read aloud, not whether.
    first = tag.find("tr")
    has_th = bool(first and first.find("th"))
    header: list[str] = []
    if has_th or len(rows) > 1:
        header = rows[0]
        rows = rows[1:]
    if not rows:
        rows, header = [header], []
    caption = tag.find("caption")
    return RawBlock(
        kind="table",
        header=header,
        rows=rows,
        caption=_text_of(caption) if caption else None,
    )


def _figure_block(tag: Tag) -> RawBlock:
    caption = None
    parent = tag.find_parent(["figure", "div"])
    if parent is not None:
        cap = parent.find(["figcaption", "p"])
        if cap is not None and cap.find("img") is None:
            caption = _text_of(cap)
    return RawBlock(
        kind="figure",
        src=tag.get("src"),
        caption=caption or (tag.get("alt") or None),
    )


def _block_from(tag: Tag) -> RawBlock | None:
    name = tag.name.lower()
    if name == "img":
        return _figure_block(tag)
    if name == "table":
        return _table_block(tag)
    if name in _HEADING_TAGS:
        text = _text_of(tag)
        return RawBlock(kind="heading", text=text, level=_HEADING_TAGS[name]) if text else None
    text = _text_of(tag)
    return RawBlock(kind="paragraph", text=text) if text else None


def _walk_document(soup: BeautifulSoup, anchors: list[str]) -> list[tuple[str | None, RawBlock]]:
    """Walk the body in order, tagging each block with the anchor currently in force.

    Returns (anchor_id_or_None, block) pairs. Blocks appearing before the first
    anchor carry None, so content the TOC never pointed at is still captured rather
    than silently dropped.
    """
    body = soup.find("body") or soup
    wanted = set(anchors)
    current: str | None = None
    out: list[tuple[str | None, RawBlock]] = []
    consumed: set[int] = set()

    for el in body.descendants:
        if not isinstance(el, Tag):
            continue

        el_id = el.get("id")
        if el_id and el_id in wanted:
            current = el_id

        if el.name.lower() not in _BLOCK_TAGS:
            continue
        # Skip anything already covered by an enclosing block, so a <p> inside a
        # <blockquote> is not read twice.
        if any(id(p) in consumed for p in el.parents):
            continue

        block = _block_from(el)
        if block is None:
            continue
        consumed.add(id(el))
        out.append((current, block))

    return out


def merge_thin_chapters(
    chapters: list[RawChapter], min_chars: int = MIN_CHAPTER_CHARS
) -> list[RawChapter]:
    """Fold chapters too small to stand on their own into the NEXT real chapter.

    The TOC cannot tell us whether three anchors in one document are three chapters
    or one chapter's heading lines. Content volume can.

    Merging goes FORWARD, which is the direction that matches how books are written:
    a heading and a preamble introduce the text that follows them. Meditations opens
    Book One with 'HIS FIRST BOOK' (14 characters) and 'concerning HIMSELF:' (774),
    both of which belong to 'THE FIRST BOOK' after them, not to the Introduction
    before. Merging backward would have filed them under the front matter.

    Thin chapters accumulate, so a run of them lands together in the next real
    chapter. A thin chapter at the very end has nothing ahead of it and is folded
    backward instead. No text is ever dropped - a merged chapter's heading survives
    as a heading block inside its host.
    """
    def flush_backward(
        out: list[RawChapter], blocks: list[RawBlock], kind: Kind, title: str
    ) -> None:
        for existing in reversed(out):
            if existing.kind == kind:
                existing.blocks.extend(blocks)
                return
        # Nowhere to fold into. Keep the held chapters' own title rather than
        # inventing one from the first heading - deriving it gave Atomic Habits a
        # front-matter chapter called "Ebook ISBN 9780735211308".
        out.append(RawChapter(title=title or _leading_title(blocks), kind=kind, blocks=blocks))

    out: list[RawChapter] = []
    held: list[RawBlock] = []
    held_kind: Kind | None = None
    held_title: str = ""

    for ch in chapters:
        if held:
            if held_kind == ch.kind:
                ch.blocks = held + ch.blocks      # forward merge
            else:
                flush_backward(out, held, held_kind, held_title)
            held, held_kind, held_title = [], None, ""

        if ch.char_count < min_chars:
            held, held_kind = list(ch.blocks), ch.kind
            held_title = held_title or ch.title   # the first of a run names the result
            continue
        out.append(ch)

    if held:
        flush_backward(out, held, held_kind, held_title)
    return out


def _leading_title(blocks: list[RawBlock]) -> str:
    for b in blocks:
        if b.kind == "heading" and b.text:
            return b.text
    return next((b.text[:60] for b in blocks if b.text), "Untitled")


def extract_epub(path, plan: ChapterPlan) -> list[RawChapter]:
    """Extract one EPUB into chapters of raw blocks, following the chapter plan."""
    book = epub.read_epub(str(path))

    docs: dict[str, BeautifulSoup] = {}
    order: list[str] = []
    for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
        key = _norm(item.get_name())
        docs[key] = _soup(item.get_content())
        order.append(key)

    # Which anchors does each document need to be split at, and in TOC order?
    by_doc: dict[str, list[DetectedChapter]] = {}
    for ch in plan.chapters:
        by_doc.setdefault(_norm(ch.href or ""), []).append(ch)

    chapters: list[RawChapter] = []
    for ch in plan.chapters:
        key = _norm(ch.href or "")
        soup = docs.get(key)
        if soup is None:
            continue
        anchors = [c.fragment for c in by_doc[key] if c.fragment]
        pairs = _walk_document(soup, anchors)

        if ch.fragment:
            blocks = [b for anchor, b in pairs if anchor == ch.fragment]
            # Content before the first anchor belongs to whoever opens the document.
            if ch is by_doc[key][0]:
                blocks = [b for anchor, b in pairs if anchor is None] + blocks
        else:
            blocks = [b for _, b in pairs]

        chapters.append(RawChapter(title=ch.title, kind=ch.kind, blocks=blocks))

    return merge_thin_chapters([c for c in chapters if c.blocks])
