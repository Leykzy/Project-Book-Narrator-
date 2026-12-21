"""Everything the LAN sync server needs to remember, and nothing it does not.

Two tables in one SQLite file: the devices that have paired, and the latest
progress record per book. Books themselves are not in the database — they are
`<book_id>.narr` files in the packages directory, and the manifest inside each
one is the source of truth. A database row describing a book would be a second
source of truth that could disagree with the package, which is exactly the kind
of drift `shared/schemas/` exists to prevent.

Progress is stored as the JSON it arrived as, validated against
`Progress` on the way in and out, so the wire format and the stored format
cannot diverge.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..contracts import Manifest, Progress

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    token      TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    paired_at  TEXT NOT NULL,
    last_seen  TEXT
);
CREATE TABLE IF NOT EXISTS progress (
    book_id    TEXT PRIMARY KEY,
    updated_at TEXT NOT NULL,
    record     TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class BookSummary:
    """One row of `GET /api/v1/books`, read straight from the package."""

    book_id: str
    title: str
    author: str | None
    package_version: int
    segmenter_version: str
    chapters: int
    size_bytes: int
    #: Chapters that actually carry audio. A package can be synthesised a few
    #: chapters at a time, and the phone needs to know before downloading.
    chapters_with_audio: int


class SyncStore:
    def __init__(self, db_path: Path, packages_dir: Path) -> None:
        self.packages_dir = packages_dir
        packages_dir.mkdir(parents=True, exist_ok=True)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        # The same mutex, for the same reason, as JobStore — see the long
        # note there. This store is the MORE exposed of the two: `device_for`
        # writes `last_seen` on every authenticated request, so any two
        # overlapping requests from the phone were already racing a commit.
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- devices ---------------------------------------------------------

    def pair(self, device_name: str) -> str:
        """Register a device and return its long-lived bearer token."""
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._db.execute(
                "INSERT INTO devices (token, name, paired_at) VALUES (?, ?, ?)",
                (token, device_name, _now()),
            )
            self._db.commit()
        return token

    def device_for(self, token: str) -> str | None:
        """The device name for a token, or None if it was never issued.

        Looked up in constant time per call by SQLite's index; the token is
        random and long, so there is nothing to guess.
        """
        with self._lock:
            row = self._db.execute(
                "SELECT name FROM devices WHERE token = ?", (token,)
            ).fetchone()
            if row is None:
                return None
            self._db.execute(
                "UPDATE devices SET last_seen = ? WHERE token = ?",
                (_now(), token),
            )
            self._db.commit()
        return str(row["name"])

    def devices(self) -> list[dict[str, str]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT name, paired_at, last_seen FROM devices ORDER BY paired_at"
            ).fetchall()
        return [dict(r) for r in rows]

    def unpair_all(self) -> int:
        with self._lock:
            n = self._db.execute("DELETE FROM devices").rowcount
            self._db.commit()
        return n

    # ---- books -----------------------------------------------------------

    def package_path(self, book_id: str) -> Path | None:
        """The `.narr` for a book, or None.

        `book_id` is checked against the strict SHA-256 shape before it ever
        reaches the filesystem, so a crafted id cannot walk out of the
        packages directory.
        """
        if not _is_book_id(book_id):
            return None
        path = self.packages_dir / f"{book_id}.narr"
        return path if path.is_file() else None

    def books(self) -> list[BookSummary]:
        out: list[BookSummary] = []
        for path in sorted(self.packages_dir.glob("*.narr")):
            summary = self._summarise(path)
            if summary is not None:
                out.append(summary)
        return out

    def book(self, book_id: str) -> BookSummary | None:
        path = self.package_path(book_id)
        return None if path is None else self._summarise(path)

    def _summarise(self, path: Path) -> BookSummary | None:
        try:
            with zipfile.ZipFile(path) as zf:
                manifest = Manifest.model_validate_json(zf.read("manifest.json"))
                audio = {
                    n.removeprefix("audio/").removesuffix(".opus")
                    for n in zf.namelist()
                    if n.startswith("audio/") and n.endswith(".opus")
                }
        except (zipfile.BadZipFile, KeyError, ValueError, OSError):
            # A half-copied or corrupt package must not take the listing down;
            # the phone simply does not see it until it is whole.
            return None

        return BookSummary(
            book_id=manifest.book_id,
            title=manifest.title,
            author=manifest.author,
            package_version=manifest.package_version,
            segmenter_version=manifest.segmenter_version,
            chapters=len(manifest.chapters),
            size_bytes=path.stat().st_size,
            chapters_with_audio=sum(1 for c in manifest.chapters if c.id in audio),
        )

    # ---- progress --------------------------------------------------------

    def progress(self, book_id: str) -> Progress | None:
        with self._lock:
            row = self._db.execute(
                "SELECT record FROM progress WHERE book_id = ?", (book_id,)
            ).fetchone()
        if row is None:
            return None
        return Progress.model_validate_json(row["record"])

    def all_progress(self) -> list[Progress]:
        with self._lock:
            rows = self._db.execute("SELECT record FROM progress").fetchall()
        return [Progress.model_validate_json(r["record"]) for r in rows]

    def put_progress(self, record: Progress) -> Progress:
        """Store [record] if it is newer, and return whichever one now stands.

        Newest wins, which is the only rule a book open in one place at a time
        needs — see progress.schema.json. Returning the winner rather than
        nothing means the phone learns immediately that the PC was ahead,
        without a second request.
        """
        # Read and write under one lock. "Newest wins" is a read-modify-write,
        # so without this two phones pushing the same book at once could both
        # read the same `existing` and the older record could land last and
        # win — losing the newer position rather than resolving the conflict.
        with self._lock:
            existing = self.progress(record.book_id)
            if existing is not None and existing.updated_at >= record.updated_at:
                return existing

            self._db.execute(
                "INSERT INTO progress (book_id, updated_at, record) VALUES (?, ?, ?) "
                "ON CONFLICT(book_id) DO UPDATE SET updated_at = excluded.updated_at, "
                "record = excluded.record",
                (
                    record.book_id,
                    record.updated_at.isoformat(),
                    record.model_dump_json(exclude_none=True),
                ),
            )
            self._db.commit()
        return record


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_book_id(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value)
