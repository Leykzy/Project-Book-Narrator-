"""Stage 4: getting the pictures out, and filling in their descriptions.

The model is stubbed. What matters here is everything that decides WHICH
figures get described, what happens when the model is unavailable or wrong,
and that a re-run does not pay for work already done.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from book_narrator_engine.contracts import Figure
from book_narrator_engine.pipeline import figures as fg
from book_narrator_engine.pipeline.segment import FigureSource


def _png(width: int, height: int, *, flat: bool = False) -> bytes:
    from PIL import Image

    im = Image.new("RGB", (width, height), (255, 255, 255))
    if not flat:
        # Something with real structure, like a diagram.
        for x in range(0, width, 7):
            for y in range(0, height, 5):
                im.putpixel((x, y), (0, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


# ---- what is worth describing -------------------------------------------


def test_a_tiny_image_is_decorative():
    """Spacer GIFs and inline icons, which EPUBs are full of."""
    assert fg.is_decorative(_png(16, 16)) is True


def test_a_flat_image_is_decorative():
    """A rule, a border or a blank panel: nothing to say about it."""
    assert fg.is_decorative(_png(400, 300, flat=True)) is True


def test_a_real_diagram_is_not_decorative():
    assert fg.is_decorative(_png(400, 300)) is False


def test_unreadable_bytes_are_decorative_rather_than_an_error():
    assert fg.is_decorative(b"not an image at all") is True


# ---- extraction ----------------------------------------------------------


@pytest.fixture()
def pdf_with_a_figure(tmp_path: Path) -> Path:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=400, height=400)
    page.draw_rect(pymupdf.Rect(50, 50, 350, 350), color=(0, 0, 0), width=2)
    page.insert_text((80, 200), "FRONT END", fontsize=28)
    path = tmp_path / "book.pdf"
    doc.save(str(path))
    doc.close()
    return path


def test_a_pdf_figure_is_cropped_and_recorded(pdf_with_a_figure, tmp_path):
    out = tmp_path / "figures"
    sources = [
        FigureSource(
            figure_id="fig_0001",
            chapter=1,
            caption="Figure 1: the front end",
            page=1,
            bbox=(40.0, 40.0, 360.0, 360.0),
        )
    ]

    records = fg.extract_images(pdf_with_a_figure, "pdf", sources, out)

    assert len(records) == 1
    record = records[0]
    assert record.status == "pending"
    assert record.caption == "Figure 1: the front end"
    assert record.page == 1
    assert record.bbox == [40.0, 40.0, 360.0, 360.0]
    written = out / record.file
    assert written.is_file()
    # The hash is what the description cache keys on, so it has to match the
    # bytes actually on disk.
    assert record.image_hash == hashlib.sha256(written.read_bytes()).hexdigest()


def test_a_pdf_figure_with_no_bbox_is_skipped_not_lost(pdf_with_a_figure, tmp_path):
    """A silent omission leaves no way to tell "no figure" from "lost figure"."""
    records = fg.extract_images(
        pdf_with_a_figure,
        "pdf",
        [FigureSource(figure_id="fig_0001", chapter=1, page=None, bbox=None)],
        tmp_path / "figures",
    )
    assert [r.status for r in records] == ["skipped"]
    assert records[0].id == "fig_0001"


@pytest.fixture()
def epub_with_an_image(tmp_path: Path) -> Path:
    path = tmp_path / "book.epub"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" '
            'version="3.0" unique-identifier="i"><metadata '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier '
            'id="i">x</dc:identifier><dc:title>T</dc:title>'
            '<dc:language>en</dc:language></metadata><manifest>'
            '<item id="img" href="images/fig3.png" media-type="image/png"/>'
            '<item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="c1"/></spine></package>',
        )
        z.writestr("OEBPS/c1.xhtml", "<html><body><p>Hi</p></body></html>")
        z.writestr("OEBPS/images/fig3.png", _png(300, 200))
    return path


def test_an_epub_image_is_found_by_its_file_name(epub_with_an_image, tmp_path):
    """`src` is relative to the document that held it, which is not carried
    this far — so the match is on the file name."""
    out = tmp_path / "figures"
    records = fg.extract_images(
        epub_with_an_image,
        "epub",
        [FigureSource(figure_id="fig_0001", chapter=1, src="../images/fig3.png")],
        out,
    )
    assert [r.status for r in records] == ["pending"]
    assert (out / "fig_0001.png").is_file()


def test_an_epub_image_that_is_missing_is_skipped(epub_with_an_image, tmp_path):
    records = fg.extract_images(
        epub_with_an_image,
        "epub",
        [FigureSource(figure_id="fig_0001", chapter=1, src="images/gone.png")],
        tmp_path / "figures",
    )
    assert [r.status for r in records] == ["skipped"]


# ---- describing ----------------------------------------------------------


class _Stub:
    model_name = "stub-vl:1b"

    def __init__(self, fail: bool = False):
        self.calls = 0
        self.fail = fail
        self.contexts: list[str | None] = []

    def describe(self, image, *, caption, context):
        self.calls += 1
        self.contexts.append(context)
        if self.fail:
            raise RuntimeError("model fell over")
        return f"A described figure. Caption was {caption!r}."


def _pending(figure_id: str, image_hash: str) -> Figure:
    return Figure(
        id=figure_id,
        chapter=1,
        file=f"{figure_id}.png",
        status="pending",
        image_hash=image_hash,
    )


def test_describing_fills_in_the_record(tmp_path):
    images = tmp_path / "figures"
    images.mkdir()
    (images / "fig_0001.png").write_bytes(_png(200, 200))
    records = [_pending("fig_0001", "a" * 64)]
    stub = _Stub()

    fg.describe_all(
        records,
        {"fig_0001": FigureSource(figure_id="fig_0001", chapter=1, context="nearby")},
        images,
        stub,
    )

    assert records[0].status == "done"
    assert records[0].description.startswith("A described figure.")
    assert records[0].model == "stub-vl:1b"
    # README section 4: the surrounding text is what makes the description
    # about the book's point.
    assert stub.contexts == ["nearby"]


def test_the_same_image_is_described_once(tmp_path):
    """README section 4: results are cached by image hash."""
    images = tmp_path / "figures"
    images.mkdir()
    same = _png(200, 200)
    for name in ("fig_0001.png", "fig_0002.png"):
        (images / name).write_bytes(same)
    digest = hashlib.sha256(same).hexdigest()
    records = [_pending("fig_0001", digest), _pending("fig_0002", digest)]
    stub = _Stub()

    fg.describe_all(records, {}, images, stub)

    assert stub.calls == 1, "a reprinted diagram is one piece of work"
    assert [r.status for r in records] == ["done", "done"]
    assert records[0].description == records[1].description


def test_a_figure_the_model_fails_on_stays_pending(tmp_path):
    """So a later run picks it up, instead of it being done-but-empty."""
    images = tmp_path / "figures"
    images.mkdir()
    (images / "fig_0001.png").write_bytes(_png(200, 200))
    records = [_pending("fig_0001", "b" * 64)]

    fg.describe_all(records, {}, images, _Stub(fail=True))

    assert records[0].status == "pending"
    assert records[0].description is None


def test_one_bad_figure_does_not_stop_the_others(tmp_path):
    images = tmp_path / "figures"
    images.mkdir()
    (images / "fig_0002.png").write_bytes(_png(200, 200))
    # fig_0001's file is missing entirely.
    records = [_pending("fig_0001", "c" * 64), _pending("fig_0002", "d" * 64)]

    fg.describe_all(records, {}, images, _Stub())

    assert [r.status for r in records] == ["pending", "done"]


def test_skipped_figures_are_never_sent_to_the_model(tmp_path):
    images = tmp_path / "figures"
    images.mkdir()
    records = [
        Figure(id="fig_0001", chapter=1, file="fig_0001.png", status="skipped")
    ]
    stub = _Stub()
    fg.describe_all(records, {}, images, stub)
    assert stub.calls == 0


# ---- handing the result to Stage 5 ---------------------------------------


def test_only_described_figures_are_spoken():
    """A pending or skipped figure is left out, so Stage 5 says nothing
    where it sits rather than announcing a figure it cannot describe."""
    records = [
        Figure(id="fig_0001", chapter=1, file="a.png", status="done",
               description="A real description."),
        Figure(id="fig_0002", chapter=1, file="b.png", status="pending"),
        Figure(id="fig_0003", chapter=1, file="c.png", status="skipped"),
        Figure(id="fig_0004", chapter=1, file="d.png", status="done",
               description="   "),
    ]
    assert fg.spoken_descriptions(records) == {"fig_0001": "A real description."}


# ---- the file on disk ----------------------------------------------------


def test_figures_json_matches_the_shared_schema(tmp_path):
    from jsonschema import Draft202012Validator

    schema = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "shared" / "schemas" / "figures.schema.json"
        ).read_text(encoding="utf-8")
    )
    records = [
        Figure(id="fig_0001", chapter=1, page=3, file="fig_0001.png",
               caption="A caption", description="A description.", status="done",
               model="qwen3-vl:2b", image_hash="e" * 64, bbox=[1.0, 2.0, 3.0, 4.0]),
        Figure(id="fig_0002", chapter=2, file="fig_0002.png", status="skipped"),
    ]
    path = tmp_path / "figures.json"
    fg.write_figures_json(records, path)

    Draft202012Validator(schema).validate(json.loads(path.read_text(encoding="utf-8")))
    assert [f.id for f in fg.read_figures_json(path)] == ["fig_0001", "fig_0002"]


def test_a_missing_or_corrupt_figures_file_reads_as_empty(tmp_path):
    assert fg.read_figures_json(tmp_path / "nope.json") == []
    bad = tmp_path / "figures.json"
    bad.write_text("{ not json", encoding="utf-8")
    assert fg.read_figures_json(bad) == []
