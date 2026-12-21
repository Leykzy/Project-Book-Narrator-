"""Where the model files are, independent of where the engine was started.

The model paths used to be plain relative strings, so stage 5 only worked if
the process happened to be launched from the repository root. From anywhere
else ONNX Runtime reported

    NO_SUCHFILE : Load model from models/kokoro/kokoro-v1.0.onnx failed

with the file sitting right there, several gigabytes of it. That is a bad
failure to hand someone: it names a path that looks correct, says nothing
about the working directory, and arrives hours into a run because stage 5 is
the last expensive thing to happen.

It also gets worse rather than better as the project grows — a watch folder
is launched from a shortcut, not a terminal, and Phase 5 adds a second model
to find.
"""

from __future__ import annotations

import os
from pathlib import Path

#: Point this at a models directory to override everything below. For a
#: machine where the models live on another drive, which is likely enough
#: with Qwen3-VL still to come.
MODELS_ENV = "BOOK_NARRATOR_MODELS"


def _package_root() -> Path:
    """The repository root, for a source checkout.

    `<root>/engine/book_narrator_engine/paths.py`, so three levels up from
    this file is `engine/` and four is the root.
    """
    return Path(__file__).resolve().parents[2]


def models_dir() -> Path:
    """The models directory, found rather than assumed.

    In order: the environment variable, next to the source checkout, the
    working directory, then any ancestor of it. The first that exists wins;
    if none do, the checkout's path is returned so the error names somewhere
    a person can act on instead of a bare relative path.
    """
    override = os.environ.get(MODELS_ENV)
    if override:
        return Path(override).expanduser().resolve()

    checkout = _package_root() / "models"
    cwd = Path.cwd().resolve()
    candidates = [checkout, cwd / "models", *(p / "models" for p in cwd.parents)]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return checkout


def model_file(*parts: str) -> Path:
    """A file inside the models directory, e.g. `model_file("kokoro", "x.onnx")`."""
    return models_dir().joinpath(*parts)


def require_model(*parts: str) -> Path:
    """Resolve a model file, or say clearly what is missing and where.

    Raised at load time rather than left to the library underneath, because
    "NO_SUCHFILE" plus a relative path is not something you can act on.
    """
    path = model_file(*parts)
    if not path.is_file():
        raise FileNotFoundError(
            f"Model file not found: {path}\n"
            f"Looked in: {models_dir()}\n"
            f"Set {MODELS_ENV} to the folder holding the models, or run the "
            f"engine from the project root."
        )
    return path
