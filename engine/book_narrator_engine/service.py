"""Running the engine without a terminal. CONTEXT §34.

The desktop app could tell you the engine was down and nothing more; starting
it meant a command prompt that had to stay open. Two small pieces fix that:

* The engine writes down where it lives each time it starts, in
  `%LOCALAPPDATA%\\Book Narrator\\engine.json`. The installed app has no other
  way to know: it lives in Programs and the engine lives wherever the
  repository was cloned.
* `python -m book_narrator_engine.service` starts the engine hidden, logging
  to `work/engine.log`, and returns at once. The engine then belongs to
  nobody: closing the app, or whatever launched it, does not stop a book.

Hidden rather than detached on purpose. A process with NO console makes every
console program it starts - ffmpeg, once per chapter; the voice worker - open
a window of its own. One with a hidden console passes that down instead.

Standard library only, so starting costs nothing.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

PORT = 8765
LOG = Path("work/engine.log")
MAX_LOG_BYTES = 5_000_000


def registry_path() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "share"
    return root / "Book Narrator" / "engine.json"


def register(root: Path, path: Path | None = None) -> None:
    """Record where this engine runs from. Never worth failing over."""
    target = path or registry_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"root": str(Path(root).resolve())}, indent=1),
            encoding="utf-8",
        )
    except OSError:
        pass


def claim_port(port: int, host: str = "127.0.0.1") -> socket.socket | None:
    """Bind the engine's port now, or None if another engine has it.

    Claimed BEFORE the job runner starts. Binding last, as uvicorn does, let
    a second engine pick up the queue and begin recording the same book
    before discovering it was not wanted.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        sock.bind((host, port))
    except OSError:
        sock.close()
        return None
    return sock


def _answering(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def _console_python() -> str:
    """python.exe, even when this was itself started with pythonw.exe."""
    here = Path(sys.executable)
    if here.name.lower() == "pythonw.exe":
        return str(here.with_name("python.exe"))
    return str(here)


def start(root: Path, port: int = PORT) -> str:
    """Start the engine in the background. 'already running' or 'started'."""
    if _answering(port):
        return "already running"
    log = root / LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    if log.is_file() and log.stat().st_size > MAX_LOG_BYTES:
        log.replace(log.with_suffix(".old.log"))

    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    with log.open("ab") as out:
        subprocess.Popen(
            [_console_python(), "-u", "-m", "book_narrator_engine.cli", "engine"],
            cwd=str(root),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            env={**os.environ, "PYTHONUTF8": "1"},
            creationflags=flags,
            start_new_session=sys.platform != "win32",
        )
    return "started"


if __name__ == "__main__":
    result = start(Path.cwd())
    if sys.stdout is not None:  # None under pythonw
        print(result)
