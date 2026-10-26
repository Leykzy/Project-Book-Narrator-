"""The command line entry point - the Phase 1 deliverable."""
import json
import warnings
from pathlib import Path

import pytest
from typer.testing import CliRunner

from book_narrator_engine.cli import app

warnings.filterwarnings("ignore")

SAMPLES = Path(__file__).resolve().parents[2] / "samples"
pytestmark = pytest.mark.skipif(not SAMPLES.exists(), reason="sample corpus not present")

EPUB = SAMPLES / "epub" / "art-of-war.epub"
runner = CliRunner()


def test_inspect_reports_a_book_without_processing_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["inspect", str(EPUB)])
    assert result.exit_code == 0, result.output
    assert "epub" in result.output
    assert "epub_spine" in result.output


def test_process_writes_one_json_file_per_chapter(tmp_path):
    work = tmp_path / "work"
    result = runner.invoke(app, ["process", str(EPUB), "--work", str(work)])
    assert result.exit_code == 0, result.output

    books = list(work.iterdir())
    assert len(books) == 1
    content = books[0] / "content"
    files = sorted(content.glob("ch_*.json"))
    assert len(files) == 23

    first = json.loads(files[0].read_text(encoding="utf-8"))
    assert first["id"] == "ch_001"
    assert first["blocks"]


def test_process_writes_a_chapter_index(tmp_path):
    work = tmp_path / "work"
    runner.invoke(app, ["process", str(EPUB), "--work", str(work)])
    index = json.loads(
        next(work.iterdir()).joinpath("chapters.json").read_text(encoding="utf-8")
    )
    assert len(index) == 23
    assert all({"n", "id", "title", "sentences"} <= set(e) for e in index)
    assert any("ATTACK BY STRATAGEM" in e["title"].upper() for e in index)


def test_process_is_idempotent(tmp_path):
    """Same file in, same book_id and same ids out - progress depends on it."""
    work = tmp_path / "work"
    runner.invoke(app, ["process", str(EPUB), "--work", str(work)])
    first = next(work.iterdir())
    before = (first / "content" / "ch_012.json").read_text(encoding="utf-8")

    runner.invoke(app, ["process", str(EPUB), "--work", str(work)])
    assert len(list(work.iterdir())) == 1, "a second run must not create a second book"
    after = (first / "content" / "ch_012.json").read_text(encoding="utf-8")
    assert before == after


def test_missing_file_is_rejected():
    result = runner.invoke(app, ["process", "no-such-book.epub"])
    assert result.exit_code != 0
