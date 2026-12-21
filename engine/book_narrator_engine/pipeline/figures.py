"""Stage 4: get the pictures out of the book, then describe them. README §4.

Two halves that are deliberately separate:

* **Extraction** turns each figure the segmenter found into a PNG on disk
  plus a `Figure` record. It needs no model and is fast, so it runs for
  every book whether or not Ollama is up.
* **Description** fills those records in by asking a vision model. It is
  slow (tens of seconds a figure on this CPU) and can fail, so a book whose
  descriptions never arrive still has its figures, its captions, and a
  `status` saying exactly that.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
from pathlib import Path
from typing import Callable, Iterable

from ..contracts import Figure, Figures
from .segment import FigureSource

log = logging.getLogger(__name__)

#: Render PDF regions at twice their natural size. The small type inside a
#: diagram — node labels, axis ticks — is what the model has to read, and at
#: 1x it is mush.
RENDER_SCALE = 2.0

#: Cap the longest edge after rendering. The benchmark in `engines/vision.py`
#: found the image costs about a second to read however large it is, so this
#: is about disk and memory rather than speed.
MAX_EDGE = 1400

#: Below this on either side there is nothing to describe: rules, bullets,
#: inline icons, spacer GIFs.
MIN_EDGE = 64

#: A figure whose pixels are this uniform is a rule, a border or a blank
#: panel. Measured as the mean absolute deviation from the mean grey level.
FLATNESS = 3.0


def _png(image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def is_decorative(data: bytes) -> bool:
    """Too small, or too flat, to be worth a description.

    README §4: "Skip tiny or decorative images (size threshold, solid-colour
    check)." Both checks earn their place — a scanned book is full of
    hairline rules that pass a size check by being long, and EPUBs are full
    of 1x1 spacers that pass a flatness check by being uniform.
    """
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            if width < MIN_EDGE or height < MIN_EDGE:
                return True
            # tobytes, not getdata: same numbers, no deprecation, and it
            # does not build a list of several million Python ints.
            pixels = im.convert("L").tobytes()
    except Exception:  # noqa: BLE001 - an unreadable image is not describable
        return True

    if not pixels:
        return True
    mean = sum(pixels) / len(pixels)
    deviation = sum(abs(p - mean) for p in pixels) / len(pixels)
    return deviation < FLATNESS


def _shrink(data: bytes) -> bytes:
    """Bound the longest edge, leaving smaller images untouched."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            if max(im.size) <= MAX_EDGE:
                return data
            copy = im.copy()
            copy.thumbnail((MAX_EDGE, MAX_EDGE), Image.LANCZOS)
            return _png(copy.convert("RGB"))
    except Exception:  # noqa: BLE001
        return data


def _crop_pdf(source: Path, figure: FigureSource) -> bytes | None:
    """Render one figure's region of one page.

    The bbox is already in display coordinates — see `figure_regions` in
    extract_pdf.py for why that matters on a rotated page.
    """
    if figure.page is None or figure.bbox is None:
        return None
    import pymupdf

    with pymupdf.open(str(source)) as doc:
        index = figure.page - 1
        if not (0 <= index < doc.page_count):
            return None
        page = doc[index]
        rect = pymupdf.Rect(*figure.bbox) & page.rect
        if rect.is_empty:
            return None
        pix = page.get_pixmap(
            clip=rect, matrix=pymupdf.Matrix(RENDER_SCALE, RENDER_SCALE)
        )
        return pix.tobytes("png")


def _epub_images(source: Path) -> dict[str, bytes]:
    """Every image in the package, keyed by file name and by full href.

    Keyed both ways because an `img src` is relative to the document that
    holds it, and which document that was is not carried this far. Matching
    on the file name is what actually resolves `../images/fig3.png`.
    """
    import ebooklib
    from ebooklib import epub

    out: dict[str, bytes] = {}
    try:
        book = epub.read_epub(str(source))
    except Exception:  # noqa: BLE001
        return out
    for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
        name = item.get_name()
        content = item.get_content()
        out[name] = content
        out[Path(name).name] = content
    return out


def extract_images(
    source: Path,
    fmt: str,
    sources: Iterable[FigureSource],
    out_dir: Path,
) -> list[Figure]:
    """Write one PNG per figure and return the records for figures.json.

    A figure that cannot be cropped, or that turns out to be decorative, is
    still recorded — with `status: skipped` — because a silent omission
    leaves no way to tell "there was no figure" from "the figure was lost".
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    images = _epub_images(source) if fmt == "epub" else {}
    records: list[Figure] = []

    for figure in sources:
        data: bytes | None = None
        if fmt == "epub":
            if figure.src:
                data = images.get(figure.src) or images.get(Path(figure.src).name)
        else:
            data = _crop_pdf(source, figure)

        if data is None or is_decorative(data):
            records.append(
                Figure(
                    id=figure.figure_id,
                    chapter=figure.chapter,
                    page=figure.page,
                    file=f"{figure.figure_id}.png",
                    caption=figure.caption,
                    description=None,
                    status="skipped",
                    bbox=list(figure.bbox) if figure.bbox else None,
                )
            )
            continue

        data = _shrink(data)
        name = f"{figure.figure_id}.png"
        (out_dir / name).write_bytes(data)
        records.append(
            Figure(
                id=figure.figure_id,
                chapter=figure.chapter,
                page=figure.page,
                file=name,
                caption=figure.caption,
                description=None,
                status="pending",
                image_hash=hashlib.sha256(data).hexdigest(),
                bbox=list(figure.bbox) if figure.bbox else None,
            )
        )

    return records


def describe_all(
    records: list[Figure],
    sources: dict[str, FigureSource],
    images_dir: Path,
    describer,
    *,
    report: Callable[[int, int, str], None] | None = None,
) -> list[Figure]:
    """Fill in the descriptions, caching on the image hash.

    README §4: "Results are cached by image hash." The same diagram reprinted
    in two chapters is one piece of work, and re-running a book whose figures
    have not changed costs nothing.

    A figure the model fails on keeps `status: pending` rather than being
    marked done with an empty description, so a later run picks it up again.
    """
    by_hash: dict[str, tuple[str, str]] = {}
    pending = [r for r in records if r.status == "pending"]
    total = len(pending)
    done = 0

    for record in records:
        if record.status != "pending":
            continue
        done += 1
        if report:
            report(done, total, f"figure {done} of {total}")

        if record.image_hash and record.image_hash in by_hash:
            text, model = by_hash[record.image_hash]
            record.description, record.model, record.status = text, model, "done"
            continue

        path = images_dir / record.file
        if not path.is_file():
            continue
        source = sources.get(record.id)
        try:
            text = describer.describe(
                path.read_bytes(),
                caption=record.caption,
                context=source.context if source else None,
            )
        except Exception as e:  # noqa: BLE001 - one bad figure is not a bad book
            log.warning("could not describe %s: %s", record.id, e)
            continue

        record.description = text
        record.model = getattr(describer, "model_name", None)
        record.status = "done"
        if record.image_hash:
            by_hash[record.image_hash] = (text, record.model or "")

    return records


def write_figures_json(records: list[Figure], path: Path) -> None:
    """Optional fields are ABSENT, never null.

    figures.schema.json types `page` as a plain integer and `image_hash` as
    a plain string, so a skipped figure written with explicit nulls is an
    invalid document — the same divergence as `segmenter_version` in the
    progress record, caught the same way, by validating what we write
    against the schema we publish.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        Figures(figures=records).model_dump_json(indent=1, exclude_none=True),
        encoding="utf-8",
    )


def read_figures_json(path: Path) -> list[Figure]:
    if not path.is_file():
        return []
    try:
        return Figures.model_validate_json(path.read_text(encoding="utf-8")).figures
    except Exception:  # noqa: BLE001
        return []


def spoken_descriptions(records: Iterable[Figure]) -> dict[str, str]:
    """figure_id -> description, for `synthesize_chapter`.

    Only the ones actually described. A figure that is pending or skipped is
    left out entirely, and Stage 5 then says nothing where it sits rather
    than announcing a figure it cannot describe.
    """
    return {
        r.id: r.description
        for r in records
        if r.status == "done" and (r.description or "").strip()
    }


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
