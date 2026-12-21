"""Finding the models, from wherever the engine was started.

Stage 5 used to fail with ONNX Runtime's `NO_SUCHFILE` whenever the process
was not launched from the repository root — naming a path that looked
correct, saying nothing about the working directory, and doing it hours into
a run because stage 5 is the last expensive thing to happen.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from book_narrator_engine.paths import (
    MODELS_ENV,
    model_file,
    models_dir,
    require_model,
)


@pytest.fixture(autouse=True)
def _no_override(monkeypatch):
    """Each test starts with the environment variable unset."""
    monkeypatch.delenv(MODELS_ENV, raising=False)


def test_the_models_are_found_from_an_unrelated_directory(monkeypatch, tmp_path):
    """The whole point. cwd must not decide whether the engine works."""
    from_root = models_dir()
    monkeypatch.chdir(tmp_path)
    assert models_dir() == from_root


def test_the_environment_variable_wins(monkeypatch, tmp_path):
    elsewhere = tmp_path / "models on another drive"
    elsewhere.mkdir()
    monkeypatch.setenv(MODELS_ENV, str(elsewhere))
    assert models_dir() == elsewhere.resolve()


def test_the_environment_variable_expands_a_home_path(monkeypatch):
    monkeypatch.setenv(MODELS_ENV, "~/some-models")
    assert models_dir() == (Path.home() / "some-models").resolve()


def test_a_models_folder_beside_the_working_directory_is_used(monkeypatch, tmp_path):
    """So a packaged install can keep its models next to the executable.

    The checkout's own models directory is stubbed away, because otherwise
    it always wins and this fallback is never reached.
    """
    import book_narrator_engine.paths as paths

    monkeypatch.setattr(paths, "_package_root", lambda: tmp_path / "no-checkout")
    here = tmp_path / "install"
    (here / "models").mkdir(parents=True)
    monkeypatch.chdir(here)

    assert paths.models_dir() == (here / "models")


def test_an_ancestor_of_the_working_directory_is_searched(monkeypatch, tmp_path):
    """Running from a subfolder of the project still finds the models."""
    import book_narrator_engine.paths as paths

    monkeypatch.setattr(paths, "_package_root", lambda: tmp_path / "no-checkout")
    root = tmp_path / "project"
    (root / "models").mkdir(parents=True)
    deep = root / "engine" / "work" / "somewhere"
    deep.mkdir(parents=True)
    monkeypatch.chdir(deep)

    assert paths.models_dir() == (root / "models")


def test_with_nothing_found_the_error_still_names_the_checkout(monkeypatch, tmp_path):
    """A guess is better than a bare relative path in the message."""
    import book_narrator_engine.paths as paths

    checkout = tmp_path / "checkout"
    monkeypatch.setattr(paths, "_package_root", lambda: checkout)
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.chdir(empty)

    assert paths.models_dir() == checkout / "models"


def test_model_file_joins_under_the_models_directory(monkeypatch, tmp_path):
    monkeypatch.setenv(MODELS_ENV, str(tmp_path))
    assert model_file("kokoro", "kokoro-v1.0.onnx") == (
        tmp_path.resolve() / "kokoro" / "kokoro-v1.0.onnx"
    )


def test_a_missing_model_says_what_and_where(monkeypatch, tmp_path):
    monkeypatch.setenv(MODELS_ENV, str(tmp_path))
    with pytest.raises(FileNotFoundError) as caught:
        require_model("kokoro", "kokoro-v1.0.onnx")

    message = str(caught.value)
    # Everything needed to fix it, without reading the source: the file, the
    # folder searched, and the two ways out.
    assert "kokoro-v1.0.onnx" in message
    assert str(tmp_path.resolve()) in message
    assert MODELS_ENV in message
    assert "project root" in message


def test_a_present_model_is_returned(monkeypatch, tmp_path):
    (tmp_path / "kokoro").mkdir()
    (tmp_path / "kokoro" / "voices-v1.0.bin").write_bytes(b"voices")
    monkeypatch.setenv(MODELS_ENV, str(tmp_path))

    found = require_model("kokoro", "voices-v1.0.bin")
    assert found.is_file()
    assert found.read_bytes() == b"voices"


def test_the_real_models_are_where_the_engine_expects(monkeypatch, tmp_path):
    """Guards the actual checkout, not a fixture.

    Skips rather than fails on a machine that has not downloaded them, so
    the suite stays runnable on a fresh clone.
    """
    monkeypatch.chdir(tmp_path)
    kokoro = model_file("kokoro", "kokoro-v1.0.onnx")
    if not kokoro.is_file():
        pytest.skip("Kokoro is not downloaded on this machine")
    assert require_model("kokoro", "kokoro-v1.0.onnx") == kokoro
    assert os.getcwd() == str(tmp_path), "cwd changed, so the test proved nothing"
