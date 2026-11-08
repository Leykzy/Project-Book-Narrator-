"""Stage 6: the .narr package - the only thing that crosses from PC to phone."""
import json
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from book_narrator_engine import contracts as c
from book_narrator_engine.pipeline import package as pkg

ROOT = Path(__file__).resolve().parents[2]
MANIFEST_SCHEMA = json.loads(
    (ROOT / "shared" / "schemas" / "manifest.schema.json").read_text(encoding="utf-8")
)

BOOK_ID = "9f3a1c2e4b5d6a7f8091a2b3c4d5e6f70819a2b3c4d5e6f70819a2b3c4d5e6f7"


def _chapter(n: int, title: str = "A chapter"):
    return c.Chapter(
        chapter=n, id=f"ch_{n:03d}", title=title,
        blocks=[c.ParagraphBlock(id="b1", sentences=[
            c.Sentence(id="s1", text="A sentence of narration."),
            c.Sentence(id="s2", text="And another one."),
        ])],
    )


def _work(tmp_path: Path, chapters, with_audio=True) -> Path:
    work = tmp_path / "work" / BOOK_ID
    (work / "content").mkdir(parents=True)
    (work / "audio").mkdir(parents=True)
    for ch in chapters:
        (work / "content" / f"{ch.id}.json").write_text(
            ch.model_dump_json(exclude_none=True), encoding="utf-8")
        if with_audio:
            (work / "audio" / f"{ch.id}.opus").write_bytes(b"OggS-not-really-audio")
            (work / "audio" / f"{ch.id}.timings.json").write_text(json.dumps([
                {"sid": "s1", "kind": "sentence", "start_ms": 0, "end_ms": 1500},
                {"sid": "s2", "kind": "sentence", "start_ms": 1650, "end_ms": 3000},
            ]), encoding="utf-8")
    return work


def _manifest(work: Path, chapters, **kw):
    return pkg.build_manifest(
        book_id=BOOK_ID, title="The Art of War", chapters=chapters, work_dir=work,
        source=c.Source(type="epub", has_page_numbers=False),
        voice=c.Voice(engine="kokoro", id="bm_daniel"),
        segmenter_version="1.0.0", **kw,
    )


def test_manifest_validates_against_the_shared_schema(tmp_path):
    chapters = [_chapter(1), _chapter(2)]
    work = _work(tmp_path, chapters)
    doc = json.loads(_manifest(work, chapters).model_dump_json(exclude_none=True))
    errors = list(Draft202012Validator(MANIFEST_SCHEMA).iter_errors(doc))
    assert not errors, errors[0].message


def test_duration_comes_from_the_timings(tmp_path):
    """Timings were measured on the ENCODED audio, so this agrees with the player."""
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    assert _manifest(work, chapters).chapters[0].duration_ms == 3000


def test_a_chapter_with_no_audio_has_zero_duration(tmp_path):
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters, with_audio=False)
    assert _manifest(work, chapters).chapters[0].duration_ms == 0


def test_front_matter_is_recorded_so_the_ui_can_count_body_chapters(tmp_path):
    """Art of War has 24 spine items and 13 real chapters. Both facts must survive."""
    chapters = [_chapter(1, "Preface"), _chapter(2, "Chapter I"), _chapter(3, "Index")]
    work = _work(tmp_path, chapters)
    m = _manifest(work, chapters,
                  kinds={"ch_001": "front_matter", "ch_002": "body", "ch_003": "back_matter"})
    assert [ch.kind for ch in m.chapters] == ["front_matter", "body", "back_matter"]
    assert sum(1 for ch in m.chapters if ch.kind == "body") == 1
    assert len(m.chapters) == 3, "nothing is discarded"


def test_chapters_default_to_body(tmp_path):
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    assert _manifest(work, chapters).chapters[0].kind == "body"


def test_cover_seed_is_stable_and_derived_from_the_book_id():
    """A generated cover must look the same on every device and after reprocessing."""
    assert pkg.palette_seed(BOOK_ID) == pkg.palette_seed(BOOK_ID)
    assert 0 <= pkg.palette_seed(BOOK_ID) <= 255
    assert pkg.palette_seed(BOOK_ID) != pkg.palette_seed("0" * 64)


def test_package_contains_the_expected_layout(tmp_path):
    chapters = [_chapter(1), _chapter(2)]
    work = _work(tmp_path, chapters)
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    with zipfile.ZipFile(res.path) as zf:
        names = set(zf.namelist())
    assert "manifest.json" in names
    assert {"content/ch_001.json", "content/ch_002.json"} <= names
    assert {"audio/ch_001.opus", "audio/ch_001.timings.json"} <= names


def test_stray_working_files_are_not_shipped(tmp_path):
    """pages.json and cached renders live in work/ but must never reach the phone."""
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    (work / "pages.json").write_text("{}", encoding="utf-8")
    (work / "chapters.json").write_text("[]", encoding="utf-8")
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    with zipfile.ZipFile(res.path) as zf:
        names = set(zf.namelist())
    assert "pages.json" not in names
    assert "chapters.json" not in names


def test_audio_is_stored_not_recompressed(tmp_path):
    """Opus is already compressed; re-packing it costs time on both sides."""
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    with zipfile.ZipFile(res.path) as zf:
        assert zf.getinfo("audio/ch_001.opus").compress_type == zipfile.ZIP_STORED
        assert zf.getinfo("content/ch_001.json").compress_type == zipfile.ZIP_DEFLATED


def test_manifest_can_be_read_back_without_unpacking(tmp_path):
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    assert pkg.read_manifest(res.path).book_id == BOOK_ID


def test_verify_accepts_a_complete_package(tmp_path):
    chapters = [_chapter(1), _chapter(2)]
    work = _work(tmp_path, chapters)
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    assert pkg.verify_package(res.path) == []


def test_verify_reports_a_chapter_with_no_audio(tmp_path):
    """Otherwise the player meets this as a silent chapter, with no explanation."""
    chapters = [_chapter(1), _chapter(2)]
    work = _work(tmp_path, chapters)
    (work / "audio" / "ch_002.opus").unlink()
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    problems = pkg.verify_package(res.path)
    assert any("ch_002" in p and "missing" in p for p in problems), problems


def test_verify_reports_audio_without_timings(tmp_path):
    """Audio with no timings plays, but the highlight would never move."""
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    (work / "audio" / "ch_001.timings.json").unlink()
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    assert any("timings" in p for p in pkg.verify_package(res.path))


def test_progress_is_never_inside_the_package(tmp_path):
    """It syncs separately, so re-voicing a book cannot cost you your place."""
    chapters = [_chapter(1)]
    work = _work(tmp_path, chapters)
    (work / "progress.json").write_text("{}", encoding="utf-8")
    res = pkg.write_package(_manifest(work, chapters), work, tmp_path / "packages")
    with zipfile.ZipFile(res.path) as zf:
        assert not [n for n in zf.namelist() if "progress" in n]
