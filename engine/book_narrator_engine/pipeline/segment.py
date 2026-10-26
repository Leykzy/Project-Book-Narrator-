"""Stage 3: Clean & Segment.

Turns the raw blocks from Stage 2 into the contract types the rest of the system
agrees on: blocks with ids, sentences with ids, tables flattened into one spoken
row per sentence.

The ids assigned here are the single most important output of the whole pipeline.
They join the text to the audio, the audio to the highlight, and the highlight to
your saved position. They are positional and deterministic: the same input text
always produces the same ids, which is what lets a re-processed book resume exactly
where you left off. If these rules ever change, SEGMENTER_VERSION must change with
them, so a saved position knows to fall back to a timestamp instead of landing on
the wrong line.
"""
from __future__ import annotations

import re

from ..contracts import (
    Chapter,
    FigureBlock,
    FootnoteBlock,
    HeadingBlock,
    ParagraphBlock,
    Sentence,
    TableBlock,
    TableRow,
)
from .chapters import Kind
from .extract import RawBlock, RawChapter
from .sentences import split_sentences

# Bump on ANY change to how ids are assigned or text is segmented. Progress records
# carry this; a mismatch makes the app resume from position_ms rather than trust a
# sentence id that may now point somewhere else.
SEGMENTER_VERSION = "1.0.0"

# A word split across a line break: "state- ment" -> "statement". Real hyphenated
# compounds ("well-known") keep their hyphen because they are not followed by a
# line break in the source.
_SOFT_HYPHEN = re.compile(r"(\w)[-­]\s*\n\s*(\w)")
_HYPHEN_SPACE = re.compile(r"(\w)-\s+(\w)")


def dehyphenate(text: str) -> str:
    """Rejoin words broken across a line.

    Only applies where a hyphen is followed by a line break or stray whitespace,
    which is the signature of typesetting rather than a real compound word.
    """
    text = _SOFT_HYPHEN.sub(r"\1\2", text or "")
    return _HYPHEN_SPACE.sub(r"\1\2", text)


def _row_text(header: list[str], cells: list[str], n: int) -> str:
    """Build the spoken form of a table row.

    'Row 1. Protocol: TCP. Layer: Transport.' - the header names are what make a row
    comprehensible without seeing the grid. Without them you would hear a bare list
    of values with no idea which column each belonged to.
    """
    parts: list[str] = []
    for i, cell in enumerate(cells):
        cell = (cell or "").strip()
        if not cell:
            continue
        name = header[i].strip() if i < len(header) and header[i].strip() else ""
        parts.append(f"{name}: {cell}" if name else cell)
    body = ". ".join(parts)
    return f"Row {n}. {body}." if body else f"Row {n}."


class _Ids:
    """Hands out positional ids within one chapter."""

    def __init__(self) -> None:
        self._block = 0
        self._sentence = 0

    def block(self) -> str:
        self._block += 1
        return f"b{self._block}"

    def sentence(self) -> str:
        self._sentence += 1
        return f"s{self._sentence}"

    @property
    def sentence_count(self) -> int:
        return self._sentence


def segment_chapter(
    raw: RawChapter, number: int, figure_counter: list[int] | None = None
) -> Chapter:
    """Convert one raw chapter into the contract Chapter model.

    figure_counter is a one-element list used as a book-wide running total, because
    figure ids are unique across the BOOK while block and sentence ids restart each
    chapter.
    """
    if figure_counter is None:
        figure_counter = [0]

    ids = _Ids()
    blocks: list = []

    for rb in raw.blocks:
        if rb.kind == "heading":
            text = dehyphenate(rb.text).strip()
            if not text:
                continue
            # Headings are spoken whole, so they never go through the splitter.
            blocks.append(HeadingBlock(id=ids.block(), text=text, level=rb.level))

        elif rb.kind == "paragraph":
            text = dehyphenate(rb.text).strip()
            pieces = split_sentences(text)
            if not pieces:
                continue
            blocks.append(
                ParagraphBlock(
                    id=ids.block(),
                    sentences=[Sentence(id=ids.sentence(), text=p) for p in pieces],
                )
            )

        elif rb.kind == "table":
            rows = [
                TableRow(
                    id=ids.sentence(),
                    cells=[c.strip() for c in cells],
                    text=_row_text(rb.header, cells, n),
                )
                for n, cells in enumerate(rb.rows, 1)
                if any((c or "").strip() for c in cells)
            ]
            if not rows:
                continue
            blocks.append(
                TableBlock(
                    id=ids.block(),
                    header=[h.strip() for h in rb.header] or None,
                    caption=rb.caption or None,
                    rows=rows,
                )
            )

        elif rb.kind == "figure":
            figure_counter[0] += 1
            blocks.append(
                FigureBlock(id=ids.block(), figure_id=f"fig_{figure_counter[0]:04d}")
            )

    return Chapter(
        chapter=number,
        id=f"ch_{number:03d}",
        title=raw.title,
        blocks=blocks,
    )


def segment_book(raw_chapters: list[RawChapter]) -> list[Chapter]:
    """Segment every chapter, numbering them from 1 in reading order."""
    figure_counter = [0]
    return [
        segment_chapter(raw, n, figure_counter)
        for n, raw in enumerate(raw_chapters, 1)
    ]


def speakable_units(chapter: Chapter) -> list[tuple[str, str, str]]:
    """Every unit the voice will speak, in PLAYBACK order.

    Returns (id, kind, text_to_speak). This is the bridge between Stage 3 and Stage 5:
    the synthesiser walks this list, and the timings it produces inherit this exact
    order. Footnotes are emitted directly after the sentence that references them,
    which is why playback order can differ from the order blocks appear on the page.
    """
    notes_by_id = {
        b.id: b for b in chapter.blocks if isinstance(b, FootnoteBlock)
    }
    emitted_notes: set[str] = set()
    out: list[tuple[str, str, str]] = []

    for block in chapter.blocks:
        if isinstance(block, HeadingBlock):
            out.append((block.id, "heading", block.text))

        elif isinstance(block, ParagraphBlock):
            for s in block.sentences:
                out.append((s.id, "sentence", s.text))
                for note_id in s.notes or []:
                    note = notes_by_id.get(note_id)
                    if note is None or note_id in emitted_notes:
                        continue
                    emitted_notes.add(note_id)
                    for ns in note.sentences:
                        out.append((ns.id, "footnote", ns.text))

        elif isinstance(block, TableBlock):
            for row in block.rows:
                out.append((row.id, "table_row", row.text))

        elif isinstance(block, FigureBlock):
            # The spoken description is filled in by Stage 4; Stage 5 looks it up.
            out.append((block.figure_id, "figure", ""))

    # A footnote nothing referenced still gets read, at the end, rather than silently
    # dropped - an unreferenced note is usually a parsing miss, not an empty note.
    for note_id, note in notes_by_id.items():
        if note_id not in emitted_notes:
            for ns in note.sentences:
                out.append((ns.id, "footnote", ns.text))

    return out
