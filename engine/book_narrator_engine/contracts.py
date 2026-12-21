"""Python side of the data contract in shared/schemas/.

Every model here mirrors one of the JSON Schemas. The schemas are the source of
truth - these classes must serialise to documents that validate against them, and
tests/test_contracts.py checks exactly that.
"""
from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

BBox = Annotated[list[float], Field(min_length=4, max_length=4)]

SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
BlockId = Annotated[str, Field(pattern=r"^b[0-9]+$")]
SentenceId = Annotated[str, Field(pattern=r"^s[0-9]+$")]
FigureId = Annotated[str, Field(pattern=r"^fig_[0-9]{4,}$")]
ChapterId = Annotated[str, Field(pattern=r"^ch_[0-9]{3,}$")]
SpeakableId = Annotated[str, Field(pattern=r"^(b[0-9]+|s[0-9]+|fig_[0-9]{4,})$")]


class Strict(BaseModel):
    """Reject unknown fields, the way every schema sets additionalProperties: false.

    A typo in a field name should fail loudly here rather than silently producing a
    package the phone cannot read.
    """

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


# ---------------------------------------------------------------- content/ch_NNN.json


class Sentence(Strict):
    """The atom of the system: ties text, audio, highlight and saved position together."""

    id: SentenceId
    text: str
    bbox: BBox | None = None
    notes: list[BlockId] | None = None


class HeadingBlock(Strict):
    type: Literal["heading"] = "heading"
    id: BlockId
    text: str
    level: int = Field(default=1, ge=1, le=6)
    page: int | None = Field(default=None, ge=1)
    bbox: BBox | None = None


class ParagraphBlock(Strict):
    type: Literal["paragraph"] = "paragraph"
    id: BlockId
    page: int | None = Field(default=None, ge=1)
    sentences: list[Sentence] = Field(min_length=1)


class FigureBlock(Strict):
    type: Literal["figure"] = "figure"
    id: BlockId
    figure_id: FigureId
    page: int | None = Field(default=None, ge=1)
    bbox: BBox | None = None


class TableRow(Strict):
    id: SentenceId
    cells: list[str]
    text: str  # spoken form, built from header + cells


class TableBlock(Strict):
    type: Literal["table"] = "table"
    id: BlockId
    page: int | None = Field(default=None, ge=1)
    caption: str | None = None
    header: list[str] | None = None
    rows: list[TableRow]


class FootnoteBlock(Strict):
    type: Literal["footnote"] = "footnote"
    id: BlockId
    marker: str
    page: int | None = Field(default=None, ge=1)
    sentences: list[Sentence] = Field(min_length=1)


Block = Annotated[
    Union[HeadingBlock, ParagraphBlock, FigureBlock, TableBlock, FootnoteBlock],
    Field(discriminator="type"),
]


class Chapter(Strict):
    """One chapter in READING order. Playback order lives in Timings."""

    chapter: int = Field(ge=1)
    id: ChapterId
    title: str
    blocks: list[Block]


# ------------------------------------------------- audio/ch_NNN.timings.json


SpeakKind = Literal["heading", "sentence", "figure", "footnote", "table_row"]


class Timing(Strict):
    sid: SpeakableId
    kind: SpeakKind
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)


# ------------------------------------------------------------- manifest.json


class Cover(Strict):
    type: Literal["extracted", "generated"]
    file: str | None = None
    palette_seed: int | None = Field(default=None, ge=0, le=255)


class Source(Strict):
    type: Literal["epub", "pdf", "images"]
    pages: int | None = Field(default=None, ge=1)
    ocr_pages: int | None = Field(default=None, ge=0)
    has_page_numbers: bool
    chapter_detection: (
        Literal["epub_spine", "pdf_toc", "font_heuristic", "layout_model", "fallback"] | None
    ) = None


class Voice(Strict):
    engine: Literal["kokoro", "pocket", "nano"]
    id: str
    label: str | None = None
    accent: Literal["british", "american", "other"] | None = None
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class Options(Strict):
    """Choices baked into the audio. The phone displays these; it cannot change them."""

    footnotes: Literal["read", "skip"] = "read"
    figures: Literal["describe", "caption_only", "skip"] = "describe"
    tables: Literal["rows", "skip"] = "rows"


class ChapterRef(Strict):
    n: int = Field(ge=1)
    id: ChapterId
    title: str
    # Front and back matter are kept, not discarded - still listenable - so the UI
    # counts 'body' for the chapter number it shows while offering the rest.
    kind: Literal["front_matter", "body", "back_matter"] = "body"
    duration_ms: int = Field(ge=0)
    sentence_count: int | None = Field(default=None, ge=0)
    start_page: int | None = Field(default=None, ge=1)


class Models(Strict):
    ocr: str | None = None
    figures: str | None = None
    tts: str | None = None


class Manifest(Strict):
    format_version: int = Field(default=1, ge=1)
    book_id: SHA256
    title: str = Field(min_length=1)
    author: str | None = None
    cover: Cover | None = None
    source: Source
    voice: Voice
    options: Options
    chapters: list[ChapterRef] = Field(min_length=1)
    figure_count: int | None = Field(default=None, ge=0)
    # Required by the schema and always emitted: a manifest should record what
    # produced it, so the desktop can offer a re-run when a better model arrives
    # and an odd figure description can be explained after the fact.
    models: Models = Field(default_factory=Models)
    segmenter_version: str
    created_at: datetime
    package_version: int = Field(default=1, ge=1)


# ------------------------------------------------------ figures/figures.json


class Figure(Strict):
    id: FigureId
    chapter: int = Field(ge=1)
    page: int | None = Field(default=None, ge=1)
    file: str
    caption: str | None = None
    description: str | None = None
    status: Literal["done", "pending", "skipped"]
    model: str | None = None
    edited: bool = False
    image_hash: SHA256 | None = None
    bbox: BBox | None = None


class Figures(Strict):
    figures: list[Figure] = Field(default_factory=list)


# --------------------------------------------------------------- progress


class Progress(Strict):
    book_id: SHA256
    # The chapter's filename stem, not its number. manifest.chapters[].id is
    # stored explicitly so Python and Dart never have to agree on a format
    # string; progress keys on the same thing for the same reason.
    chapter_id: str = Field(pattern=r"^ch_[0-9]{3,}$")
    sid: SpeakableId
    position_ms: int = Field(ge=0)
    segmenter_version: str | None = None
    finished: bool = False
    # A preference, not a position - but per-book, and with no timestamp of its
    # own, so it rides this record and borrows its updated_at for newest-wins.
    # See the note in progress.schema.json.
    speed: float | None = Field(default=None, ge=0.5, le=3.0)
    updated_at: datetime
    device: str
