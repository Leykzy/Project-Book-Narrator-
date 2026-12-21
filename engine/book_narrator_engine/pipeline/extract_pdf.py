"""Stage 2a: Extract (digital PDF pages).

PyMuPDF gives text with font size and a bounding box. Font size is what separates a
heading from a paragraph; the bounding box is what later lets you tap a line on a
page image to jump there.

The job this file does that the EPUB path never needs is removing page furniture -
running heads, running feet and page numbers. Those are printed on every page and
belong to the paper, not the book. Read aloud they are maddening: "Chapter Three.
Forty-one. Chapter Three. Forty-two."

Furniture is found by REPETITION, not by position. Text near the top of a page is
not automatically a header - in Atomic Habits the first line at y=75 is ordinary
prose. What marks furniture is the same text, in the same band, on page after page.
"""
from __future__ import annotations

import re
import statistics
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf

from .chapters import ChapterPlan
from .extract import RawBlock, RawChapter, merge_thin_chapters

# Fraction of page height treated as the top and bottom bands.
#
# 0.18, not something tighter. Compiler Construction prints its page number at
# y=98 on a 612pt page - 16% down - so a 12% band missed it completely. The width
# is safe because membership of a band is only a precondition: what actually marks
# furniture is recurring across pages at a steady height.
BAND = 0.18
# A line must recur in at least this share of pages to count as furniture.
FURNITURE_SHARE = 0.30
# Furniture is printed at the same height every time. Slide content that happens to
# repeat drifts around; a running head does not. Measured in points.
MAX_POSITION_SPREAD = 12.0
# Below this many pages there is not enough repetition to judge.
MIN_PAGES_FOR_FURNITURE = 5
# A line at least this fraction of the page wide spans the columns rather than
# sitting in one, so it is excluded when looking for the gutter between them.
SPANNING_WIDTH = 0.6
# A column gutter must be at least this wide, as a percentage of page width.
GUTTER_MIN_WIDTH = 4
# ...and its centre must fall in the middle of the page. The blank margins down
# either side are not gutters.
GUTTER_SEARCH = (25, 75)
# Longest edge, in pixels, that a scanned page is rendered to before OCR.
# ~1600px puts a book page near 190 dpi, which is the usual accuracy sweet spot.
# Going higher does not help: OCR cost tracks the number of TEXT LINES, not pixels
# - measured 0.9MP/92 lines at 258s against 2.3MP/109 lines at 226s.
OCR_TARGET_PX = 1600

# A block whose font is this much larger than body text is a heading.
HEADING_RATIO = 1.18
# Headings are short. Anything longer is a pull quote or large-set body text.
HEADING_MAX_CHARS = 120

_DIGITS = re.compile(r"\d+")
_WS = re.compile(r"\s+")
# Control codes left behind when a font's encoding was never mapped to Unicode.
# A LaTeX deck's BNF brackets come through as U+0002..U+0014 while the words around
# them extract perfectly. They are unspeakable and must not reach the voice, but
# they are no reason to discard the page - see MIN_REAL_WORDS in ingest.py.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Digits and punctuation only - no letters anywhere.
_BARE_NUMBER = re.compile(r"[\d\s.,:;()\[\]/\\|-]+")


@dataclass
class _Line:
    text: str
    size: float
    y0: float
    x0: float
    bbox: tuple[float, float, float, float]


def _normalise_for_repeat(text: str) -> str:
    """Collapse the varying part of furniture so the constant part can be counted.

    'Page 2 of 14' and 'Page 3 of 14' both become 'page # of #'. A bare page number
    becomes '#', which is why plain numbers are caught as readily as templates.
    """
    return _WS.sub(" ", _DIGITS.sub("#", (text or "").strip().lower())).strip()


def _page_lines(page: pymupdf.Page) -> list[_Line]:
    """Read a page's lines, in VISUAL coordinates.

    PyMuPDF reports geometry in the page's unrotated space. When a page carries a
    /Rotate of 90 - as every page of the Compiler Construction deck does - that
    space is turned on its side relative to what a reader sees: text runs down the
    x axis and a line's "height" is its length. Sorting that by (y, x) reads the
    page sideways and interleaves unrelated lines into nonsense.

    Mapping each box through the page's rotation matrix puts everything back into
    the orientation a person sees, so every downstream rule - header and footer
    bands, column gutters, reading order - can assume ordinary top-to-bottom,
    left-to-right geometry.
    """
    matrix = page.rotation_matrix
    out: list[_Line] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line.get("spans", []) if s["text"].strip()]
            if not spans:
                continue
            text = _CONTROL.sub(" ", " ".join(s["text"] for s in spans)).strip()
            if not text:
                continue
            box = pymupdf.Rect(line["bbox"]) * matrix
            box.normalize()
            out.append(
                _Line(
                    text=_WS.sub(" ", text),
                    size=max(s["size"] for s in spans),
                    y0=box.y0,
                    x0=box.x0,
                    bbox=(box.x0, box.y0, box.x1, box.y1),
                )
            )
    return out


def ocr_page_lines(
    page: pymupdf.Page, engine, target_px: int = OCR_TARGET_PX
) -> list[_Line]:
    """Read a scanned page with OCR, returning the same _Line shape as the digital path.

    Producing identical structures is the whole point: furniture removal, column
    detection, heading classification and reading order then work on an OCR'd page
    without knowing it was OCR'd.

    Two conversions make that true. Paddle works in PIXELS, so every box is scaled
    back to PDF points. And OCR reports no font size, so line HEIGHT stands in for
    it - bigger type draws a taller box, which is all HEADING_RATIO needs.
    """
    rect = page.rect
    longest_pt = max(rect.width, rect.height) or 1.0
    dpi = max(72, min(300, int(target_px / (longest_pt / 72))))
    pixmap = page.get_pixmap(dpi=dpi)

    scale = 72.0 / dpi  # pixels -> points
    with tempfile.TemporaryDirectory() as tmp:
        image_path = Path(tmp) / "page.png"
        pixmap.save(str(image_path))
        recognised = engine.recognise(str(image_path))

    lines: list[_Line] = []
    for item in recognised:
        x0, y0, x1, y1 = (v * scale for v in item.bbox)
        text = _CONTROL.sub(" ", item.text).strip()
        if not text:
            continue
        lines.append(
            _Line(
                text=_WS.sub(" ", text),
                size=max(1.0, y1 - y0),  # box height stands in for font size
                y0=y0,
                x0=x0,
                bbox=(x0, y0, x1, y1),
            )
        )
    return lines


def furniture_from_lines(
    pages: dict[int, tuple[list[_Line], float]]
) -> set[tuple[str, str]]:
    """Find running heads, feet and page numbers by how often they recur.

    Takes already-gathered lines rather than reading the document itself, because
    on a scanned book the only lines that exist came out of OCR. Reading the text
    layer here would find nothing at all and quietly remove no furniture - which
    is exactly what used to happen: 'MY QUEEN.' and a page number on every page,
    read aloud every page.

    pages maps page number to (lines, page height).
    Returns (band, normalised_text) pairs, where band is 'top' or 'bottom'.
    """
    if len(pages) < MIN_PAGES_FOR_FURNITURE:
        return set()

    seen: Counter[tuple[str, str]] = Counter()
    positions: dict[tuple[str, str], list[float]] = {}

    for lines, height in pages.values():
        height = height or 1.0
        top_cut, bottom_cut = height * BAND, height * (1 - BAND)
        bands: dict[str, dict[str, float]] = {"top": {}, "bottom": {}}
        for line in lines:
            if line.y0 <= top_cut:
                band = "top"
            elif line.y0 >= bottom_cut:
                band = "bottom"
            else:
                continue
            key = _normalise_for_repeat(line.text)
            if key:
                bands[band].setdefault(key, line.y0)
        for band, found in bands.items():
            for text, y in found.items():
                seen[(band, text)] += 1
                positions.setdefault((band, text), []).append(y)

    threshold = max(2, int(len(pages) * FURNITURE_SHARE))
    furniture = set()
    for key, ys in positions.items():
        # Count how many occurrences sit at the SAME height, rather than asking
        # whether all of them agree. Standard deviation is not robust: the logo on
        # the scanned deck appeared 12 times at y = 4.8 to 9.0 with a single stray
        # at 57.0, and that one outlier pushed the deviation to 13.8 - just past
        # the limit - so nothing was removed at all. Measuring agreement against
        # the median lets the outlier simply not count.
        middle = statistics.median(ys)
        consistent = sum(1 for y in ys if abs(y - middle) <= MAX_POSITION_SPREAD)
        if consistent >= threshold:
            furniture.add(key)
    return furniture


def detect_furniture(doc: pymupdf.Document, page_numbers: list[int]) -> set[tuple[str, str]]:
    """Furniture from a document's digital text layer. Scanned pages need OCR
    lines instead - see furniture_from_lines, which this delegates to."""
    return furniture_from_lines(
        {n: (_page_lines(doc[n]), doc[n].rect.height) for n in page_numbers}
    )


def _modal_size(lines: list[_Line], fallback: float = 12.0) -> float:
    """The size most CHARACTERS are set in - body text, by definition.

    Correct for a digital page, where font sizes are exact repeated values and the
    mode is sharp. Do NOT use it on OCR output: see _ocr_body_size.
    """
    weights: Counter[float] = Counter()
    for line in lines:
        weights[round(line.size, 1)] += len(line.text)
    return weights.most_common(1)[0][0] if weights else fallback


def _ocr_body_size(lines: list[_Line], fallback: float = 12.0) -> float:
    """Body size for an OCR'd page: the MEDIAN line height, not the mode.

    OCR reports no font size, so box height stands in for it - and box height is
    noisy, because a line's height depends on whether it happens to contain an
    ascender or a descender. That skews the distribution right, and the mode lands
    below the real centre: on the scanned deck the modal height was 14.4 while the
    median was 16.8, so the median was already 1.17x the mode. Measured against the
    mode, 48% of lines cleared HEADING_RATIO and were read as headings; against the
    median, 18%, and the survivors are real titles.

    The ratio is left alone deliberately. Real headings in OCR can sit only ~1.2x
    above body text, so raising it loses them - it was the baseline that was wrong.
    """
    heights = [l.size for l in lines if l.text.strip()]
    return statistics.median(heights) if heights else fallback


def _body_font_size(doc: pymupdf.Document, page_numbers: list[int]) -> float:
    """The size most characters are set in. Headings are measured against this."""
    lines: list[_Line] = []
    for n in page_numbers[:60]:
        lines.extend(_page_lines(doc[n]))
    return _modal_size(lines)


def _is_furniture(line: _Line, height: float, furniture: set[tuple[str, str]]) -> bool:
    top_cut, bottom_cut = height * BAND, height * (1 - BAND)
    if line.y0 <= top_cut:
        band = "top"
    elif line.y0 >= bottom_cut:
        band = "bottom"
    else:
        return False
    return (band, _normalise_for_repeat(line.text)) in furniture


def find_gutter(lines: list[_Line], width: float) -> float | None:
    """Locate the empty vertical channel between two columns, if there is one.

    Reading a two-column page in plain top-to-bottom order interleaves the columns
    line by line and produces nonsense: "Factoring out lexical analysis as a
    separate phase makes Syntactic analysis is complicated enough: grammar for C
    has around 200 more efficient scanners can be built from REs". Spoken aloud
    that is gibberish, so the columns have to be separated before anything else.

    Only the middle of the page is considered - the blank margins either side are
    not gutters.
    """
    if width <= 0 or len(lines) < 6:
        return None

    # Lines spanning most of the page are mastheads, headlines and full-width
    # captions. They sit ACROSS any gutter, so counting them fills the channel and
    # no gutter is ever found - which is how a two-column dime novel was read as
    # one column, interleaving its columns into nonsense. _reading_order already
    # treats such lines separately, as band separators, so excluding them here
    # keeps the two halves consistent.
    occupied = [False] * 101
    for line in lines:
        if (line.bbox[2] - line.bbox[0]) >= width * SPANNING_WIDTH:
            continue
        start = max(0, min(100, int(line.bbox[0] / width * 100)))
        end = max(0, min(100, int(line.bbox[2] / width * 100)))
        for i in range(start, end + 1):
            occupied[i] = True

    best: tuple[int, int] | None = None
    run = 0
    for i, taken in enumerate(occupied):
        if not taken:
            run += 1
            continue
        if run >= GUTTER_MIN_WIDTH:
            lo, hi = i - run, i - 1
            if GUTTER_SEARCH[0] <= (lo + hi) / 2 <= GUTTER_SEARCH[1]:
                if best is None or (hi - lo) > (best[1] - best[0]):
                    best = (lo, hi)
        run = 0

    if best is None:
        return None
    return (best[0] + best[1]) / 2 / 100 * width


def _reading_order(lines: list[_Line], width: float) -> list[_Line]:
    """Put lines into the order a person would read them."""
    gutter = find_gutter(lines, width)
    if gutter is None:
        return sorted(lines, key=lambda l: (round(l.y0, 1), l.x0))

    # A line crossing the gutter spans both columns - a title or a full-width
    # figure caption. These break the page into horizontal bands.
    spanning = [l for l in lines if l.bbox[0] < gutter < l.bbox[2]]
    columned = [l for l in lines if not (l.bbox[0] < gutter < l.bbox[2])]
    spanning.sort(key=lambda l: l.y0)

    boundaries = [l.y0 for l in spanning] + [float("inf")]
    out: list[_Line] = []
    low = float("-inf")
    for index, high in enumerate(boundaries):
        band = [l for l in columned if low <= l.y0 < high]
        left = sorted((l for l in band if l.x0 < gutter), key=lambda l: l.y0)
        right = sorted((l for l in band if l.x0 >= gutter), key=lambda l: l.y0)
        out.extend(left)
        out.extend(right)
        if index < len(spanning):
            out.append(spanning[index])
        low = high
    return out


def _blocks_for_page(
    page: pymupdf.Page,
    body_size: float,
    furniture: set[tuple[str, str]],
    detect_tables: bool = True,
    ocr_engine=None,
    raw_lines: list[_Line] | None = None,
) -> list[RawBlock]:
    height = page.rect.height or 1.0
    raw = _page_lines(page) if raw_lines is None else raw_lines
    if ocr_engine is not None:
        # An OCR'd page must be measured against ITSELF. body_size was derived from
        # the document's digital text, which a scanned page does not have, so it
        # falls back to 12pt - while OCR "sizes" are box heights in this page's own
        # scale and ran to ~98pt. Every line then cleared HEADING_RATIO and the page
        # came out as 92 headings and no prose at all.
        body_size = _ocr_body_size(raw, fallback=body_size)
    lines = [l for l in raw if not _is_furniture(l, height, furniture)]
    if not lines:
        return []
    lines = _reading_order(lines, page.rect.width or 1.0)

    blocks: list[RawBlock] = []
    buffer: list[_Line] = []

    def flush() -> None:
        if not buffer:
            return
        text = " ".join(l.text for l in buffer).strip()
        # A paragraph made of nothing but digits is a page or slide number that
        # escaped furniture detection - it is unreadable aloud and carries no
        # meaning. Anything with a word in it is kept.
        if text and not _BARE_NUMBER.fullmatch(text):
            blocks.append(RawBlock(kind="paragraph", text=text))
        buffer.clear()

    # Two different boxes for two different jobs. `regions` are the grown
    # crop areas, used to emit the figure blocks below. `label_zones` are the
    # artwork alone, used to decide what is NOT prose — see
    # figure_label_zones for why deleting must use the tighter of the two.
    regions = figure_regions(page)
    label_zones = figure_label_zones(page)

    for line in lines:
        if _is_figure_label(line, label_zones):
            # Deliberately no flush(): a label sitting between two lines of
            # prose should join them, not split the paragraph in two.
            continue
        is_heading = (
            line.size >= body_size * HEADING_RATIO
            and len(line.text) <= HEADING_MAX_CHARS
        )
        if is_heading:
            flush()
            level = 1 if line.size >= body_size * 1.6 else 2
            blocks.append(RawBlock(kind="heading", text=line.text, level=level))
        else:
            buffer.append(line)
    flush()

    # Tables are read row by row, so they are captured as structure, not flat text.
    #
    # This is by far the most expensive thing on the page - around 500ms, against
    # 1.5ms for the text itself, so over two minutes on a 256 page book. There is no
    # safe shortcut: an earlier attempt skipped pages that drew few vector graphics,
    # on the assumption that the finder needs ruled lines. Measuring every page of
    # the corpus disproved it - ten of the eleven table pages in Compiler
    # Construction draw nothing at all, because the finder also aligns bare text.
    # So the only honest options are to pay the cost or to turn detection off, and
    # that is what the flag is for.
    if detect_tables:
        try:
            for table in page.find_tables().tables:
                rows = [
                    [(c or "").strip() for c in row]
                    for row in table.extract()
                    if any((c or "").strip() for c in row)
                ]
                if len(rows) >= 2:
                    blocks.append(RawBlock(kind="table", header=rows[0], rows=rows[1:]))
        except Exception:
            # Best-effort: a table-finding failure must not cost us the page's text.
            pass

    for rect in regions:
        blocks.append(
            RawBlock(
                kind="figure",
                src=None,
                page=page.number + 1,
                bbox=(rect.x0, rect.y0, rect.x1, rect.y1),
            )
        )

    return blocks


#: Below this a "figure" is a rule, a bullet or a logo, not something worth
#: describing. Area in PDF points squared.
MIN_FIGURE_AREA = 10_000

#: How far outside a drawing to look for labels that belong to it. A parse
#: tree's node names are page text sitting on top of vector strokes, not part
#: of any image, so a region cropped to the strokes alone cuts them in half.
LABEL_MARGIN = 12.0

#: A line must be essentially WHOLLY inside the artwork to be deleted. At
#: 0.75 the last line of a paragraph beside a chart was being removed.
LABEL_OVERLAP = 0.97

#: Both sides of a candidate, before deleting any text on account of it. A
#: diagram is two-dimensional; a rule, an underline and a table-of-contents
#: dotted leader are all long and thin, and all are vector drawings that
#: `get_drawings` reports exactly like a diagram. Without this, a contents
#: page loses its entries and body paragraphs lose their last line.
MIN_LABEL_ZONE_SIDE = 90.0

#: Diagram labels are short: "front end", "errors", "<id:x>". A LONG line
#: inside a figure's bounds is prose that the layout happened to wrap around
#: the picture, and dropping it would delete a real sentence from the book.
#: This is the guard that keeps the rule conservative.
LABEL_MAX_CHARS = 60


def _is_figure_label(line: _Line, regions: list[pymupdf.Rect]) -> bool:
    """Is this line part of a diagram rather than part of the text?

    On a slide a diagram's labels are page text like any other, so Stage 2
    swept them into the surrounding paragraph and Stage 5 read them aloud as
    a sentence: "back code end end errors Implications: intermediate
    representation (IR) front end maps legal code into IR back end...". The
    listener heard a stream of disconnected words, and then heard the same
    diagram described properly a moment later.

    The regions are already known — `figure_regions` computes them to grow
    each crop around exactly these labels — so the words that go into the
    picture can be taken out of the prose.
    """
    if len(line.text) > LABEL_MAX_CHARS:
        return False
    box = pymupdf.Rect(line.bbox)
    area = abs(box.get_area())
    if box.is_empty or area <= 0:
        return False
    for region in regions:
        overlap = pymupdf.Rect(box) & region
        if not overlap.is_empty and abs(overlap.get_area()) / area >= LABEL_OVERLAP:
            return True
    return False


def figure_label_zones(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Where a line of text would be part of a picture rather than prose.

    The ARTWORK plus a small margin — deliberately not the grown crop region
    that `figure_regions` returns. The grown region swallows any word near
    it and then merges with its neighbours, so on a prose page one
    decorative rule can chain a region across a column of body text. Using
    it to delete text removed the last line of real paragraphs: "that will
    define your future self.", "percent better every day counts for a lot in
    the long-run." Those are sentences, not labels.

    Growing is right for CROPPING, where including a stray word costs
    nothing. It is wrong for DELETING, where including a stray word costs a
    sentence.
    """
    # EMBEDDED IMAGES only, never vector drawings. A bitmap on the page is
    # unambiguously a picture; `get_drawings` reports rules, underlines,
    # table borders and contents-page leaders identically to a diagram, and
    # clusters of them sprawl across body text.
    out: list[pymupdf.Rect] = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        if abs(rect.get_area()) < MIN_FIGURE_AREA:
            continue
        if rect.width < MIN_LABEL_ZONE_SIDE or rect.height < MIN_LABEL_ZONE_SIDE:
            continue
        reach = rect + (-LABEL_MARGIN, -LABEL_MARGIN, LABEL_MARGIN, LABEL_MARGIN)
        out.append((reach * page.rotation_matrix) & page.rect)
    return out


def _artwork(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Candidate figure areas in UNROTATED space, each with its margin."""
    candidates: list[pymupdf.Rect] = []
    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        if abs(rect.get_area()) >= MIN_FIGURE_AREA:
            candidates.append(rect)
    strokes = [pymupdf.Rect(d["rect"]) for d in page.get_drawings()]
    for cluster in _merge(strokes, gap=LABEL_MARGIN):
        if abs(cluster.get_area()) >= MIN_FIGURE_AREA:
            candidates.append(cluster)
    return [
        c + (-LABEL_MARGIN, -LABEL_MARGIN, LABEL_MARGIN, LABEL_MARGIN)
        for c in candidates
    ]


def figure_regions(page: pymupdf.Page) -> list[pymupdf.Rect]:
    """Where the figures are on this page, as regions worth cropping.

    Not simply `get_image_info()`. A diagram in a digital PDF is rarely one
    embedded bitmap: Compiler Construction draws its parse trees as vector
    strokes with the node labels set as ordinary page text on top. Cropping
    to the image or the strokes alone produces a picture of circles and lines
    with the words sliced off at the edge — which is exactly what the model
    then fails to explain.

    So each candidate region is grown to include any text that sits on or
    just beside it, and overlapping regions are merged.

    **Coordinate spaces.** `get_image_info`, `get_drawings` and `get_text`
    all report UNROTATED coordinates, while `get_pixmap(clip=...)` and
    `page.rect` are in the rotated, as-displayed space. On a 90-degree page
    — Compiler Construction is landscape slides, so every page — passing one
    to the other crops the wrong rectangle: the first figure pulled out of
    this book was sideways and had its labels sliced off. The work is done
    unrotated, where the data comes from, and the result is transformed once
    on the way out, so everything downstream has display coordinates.
    """
    candidates: list[pymupdf.Rect] = []

    for info in page.get_image_info():
        rect = pymupdf.Rect(info["bbox"])
        if abs(rect.get_area()) >= MIN_FIGURE_AREA:
            candidates.append(rect)

    # Vector artwork, which is how most textbook diagrams are actually drawn.
    strokes = [pymupdf.Rect(d["rect"]) for d in page.get_drawings()]
    for cluster in _merge(strokes, gap=LABEL_MARGIN):
        if abs(cluster.get_area()) >= MIN_FIGURE_AREA:
            candidates.append(cluster)

    if not candidates:
        return []

    words = [pymupdf.Rect(w[:4]) for w in page.get_text("words")]
    grown: list[pymupdf.Rect] = []
    for region in candidates:
        reach = pymupdf.Rect(region) + (
            -LABEL_MARGIN,
            -LABEL_MARGIN,
            LABEL_MARGIN,
            LABEL_MARGIN,
        )
        box = pymupdf.Rect(region)
        for word in words:
            if reach.intersects(word):
                box |= word
        grown.append(box)

    merged = [r for r in _merge(grown, gap=0.0) if abs(r.get_area()) >= MIN_FIGURE_AREA]
    # Into display space, and only then clipped to the page as displayed.
    return [(r * page.rotation_matrix) & page.rect for r in merged]


def _merge(rects: list[pymupdf.Rect], *, gap: float) -> list[pymupdf.Rect]:
    """Union rectangles that touch or nearly touch, repeatedly until stable."""
    out = [pymupdf.Rect(r) for r in rects if not r.is_empty]
    changed = True
    while changed:
        changed = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a = pymupdf.Rect(out[i]) + (-gap, -gap, gap, gap)
                if a.intersects(out[j]):
                    out[i] |= out[j]
                    del out[j]
                    changed = True
                    break
            if changed:
                break
    return out


def extract_pdf(
    path: str | Path,
    plan: ChapterPlan,
    *,
    detect_tables: bool = True,
    ocr_engine=None,
    ocr_pages: set[int] | None = None,
) -> list[RawChapter]:
    """Extract a digital PDF into chapters of raw blocks, following the chapter plan.

    detect_tables dominates the runtime - roughly 500ms a page against 1.5ms for
    everything else. Leave it on for real processing, where a couple of minutes is
    nothing beside synthesis; turn it off for tests and for quick inspection passes
    that only care about the prose.
    """
    doc = pymupdf.open(str(path))
    try:
        all_pages = list(range(doc.page_count))

        # Gather every page's lines FIRST, from OCR where the page needs it.
        # Furniture detection and the body font size are both derived from these,
        # and both were previously computed from the digital text layer alone - so
        # on a scanned book they saw nothing and removed no running heads at all.
        # Doing it in one pass also means a page is never OCR'd twice.
        def wants_ocr(n: int) -> bool:
            return (
                ocr_engine is not None
                and ocr_pages is not None
                and (n + 1) in ocr_pages
            )

        gathered: dict[int, list[_Line]] = {}
        for n in all_pages:
            gathered[n] = (
                ocr_page_lines(doc[n], ocr_engine) if wants_ocr(n) else _page_lines(doc[n])
            )

        furniture = furniture_from_lines(
            {n: (lines, doc[n].rect.height) for n, lines in gathered.items()}
        )
        # The global body size comes from digital pages only: OCR "sizes" are box
        # heights on a different scale, and mixing them would corrupt the figure
        # for everyone. OCR'd pages derive their own inside _blocks_for_page.
        digital = [l for n, lines in gathered.items() if not wants_ocr(n) for l in lines]
        body_size = _modal_size(digital)

        chapters: list[RawChapter] = []
        for ch in plan.chapters:
            start = (ch.start_page or 1) - 1
            end = (ch.end_page or ch.start_page or doc.page_count) - 1
            blocks: list[RawBlock] = []
            for n in range(max(0, start), min(end, doc.page_count - 1) + 1):
                blocks.extend(
                    _blocks_for_page(
                        doc[n], body_size, furniture, detect_tables,
                        ocr_engine=ocr_engine if wants_ocr(n) else None,
                        raw_lines=gathered.get(n),
                    )
                )
            if blocks:
                chapters.append(RawChapter(title=ch.title, kind=ch.kind, blocks=blocks))

        return merge_thin_chapters(chapters)
    finally:
        doc.close()
