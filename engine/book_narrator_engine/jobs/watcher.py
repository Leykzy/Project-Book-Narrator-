"""The watch folder — README §4, Stage 1.

> any book dropped into the watch folder is queued and processed
> automatically, with no click needed. The engine waits until the file has
> stopped changing (copy finished) before starting, then moves the original
> into `originals/`.

Polling, not filesystem events. A book is dropped in perhaps twice a week, so
there is nothing to gain from `watchdog` and something to lose: inotify and
ReadDirectoryChangesW disagree about what happens when a file is still being
written, and the thing this has to get right is precisely *not* grabbing a
half-copied file. Comparing size and mtime across two polls answers that
question directly, on every platform, with no dependency.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..pipeline.ingest import compute_book_id
from .store import Job, JobStore

log = logging.getLogger(__name__)

#: What may be dropped in. Deliberately the same set the phone may upload.
WATCHED_SUFFIXES = {".epub", ".pdf"}

#: A file must look identical across two consecutive polls before it is
#: touched. With the default poll that means a book is picked up a few
#: seconds after the copy finishes, and a slow copy over Wi-Fi is never
#: mistaken for a finished one.
DEFAULT_POLL_SECONDS = 4.0


@dataclass(frozen=True)
class Seen:
    size: int
    mtime_ns: int


@dataclass(frozen=True)
class Accepted:
    """One book taken out of the watch folder."""

    book_id: str
    source: Path
    #: None when the PC already had this book — nothing was queued.
    job: Job | None
    duplicate: bool


class WatchFolder:
    """Watches one directory and feeds the queue.

    Everything happens in [scan_once], which is synchronous and returns what
    it did, so the behaviour can be tested without threads or sleeping.
    """

    def __init__(
        self,
        folder: Path,
        *,
        originals: Path,
        store: JobStore,
        packages: Path,
        voice: str = "bm_daniel",
        on_queued: Callable[[], None] | None = None,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
    ) -> None:
        self.folder = Path(folder)
        self.originals = Path(originals)
        self.packages = Path(packages)
        self._store = store
        self._voice = voice
        self._on_queued = on_queued or (lambda: None)
        self._poll = poll_seconds

        self._seen: dict[Path, Seen] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ---- lifecycle -------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        self._thread = threading.Thread(
            target=self._loop, name="watch-folder", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None:
            t.join(timeout=timeout)
        self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan_once()
            except Exception:  # noqa: BLE001
                # Same rule as the job runner's loop: nothing may escape, or
                # the thread dies and the folder silently stops working while
                # the engine looks perfectly healthy.
                log.exception("watch folder scan failed; continuing")
            self._stop.wait(self._poll)

    # ---- the work --------------------------------------------------------

    def candidates(self) -> list[Path]:
        """Files worth considering, newest last.

        Only the top level: a folder dropped in is not walked, because the
        things people drop into a folder of books are books, and recursing
        would also pick up whatever `originals/` is nested inside it if
        someone points the two at the same place.
        """
        if not self.folder.is_dir():
            return []
        out = []
        for p in sorted(self.folder.iterdir()):
            if not p.is_file():
                continue
            if p.name.startswith(".") or p.name.startswith("~$"):
                continue  # partial downloads and Office lock files
            if p.suffix.lower() not in WATCHED_SUFFIXES:
                continue
            out.append(p)
        return out

    def scan_once(self) -> list[Accepted]:
        """Look once, and take whatever has finished arriving."""
        accepted: list[Accepted] = []
        current: dict[Path, Seen] = {}

        for path in self.candidates():
            try:
                stat = path.stat()
            except OSError:
                continue  # vanished between listing and stat
            now = Seen(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
            current[path] = now

            before = self._seen.get(path)
            if before is None or before != now:
                # First sighting, or it changed since the last poll: still
                # being copied. Wait for it to settle.
                continue
            if now.size == 0:
                continue

            try:
                taken = self._accept(path)
            except OSError as e:
                # Locked by the copier, or a permissions problem. Leave it
                # and try again next time rather than losing the book.
                log.warning("could not take %s: %s", path.name, e)
                continue
            if taken is not None:
                accepted.append(taken)
                current.pop(path, None)

        self._seen = current
        return accepted

    def _accept(self, path: Path) -> Accepted | None:
        book_id = compute_book_id(path)

        self.originals.mkdir(parents=True, exist_ok=True)
        # Named by book_id so two books called "book.pdf" cannot collide, and
        # so the same book dropped twice lands on the same name.
        destination = self.originals / f"{book_id[:16]}-{path.name}"

        already = (
            self._store.by_book_id(book_id) is not None
            or (self.packages / f"{book_id}.narr").is_file()
        )

        # Is this book already sitting in originals under some other name?
        # Dropping "republic.epub" and then "republic (1).epub" would
        # otherwise leave two identical copies, and the whole point of
        # book_id being the file's hash is that those are one book.
        kept = next(iter(sorted(self.originals.glob(f"{book_id[:16]}-*"))), None)

        # The file leaves the folder either way. A drop zone is not a
        # library, and anything left in it is re-examined on every poll for
        # as long as the engine runs.
        if kept is not None:
            # The bytes are already safe under `kept` — same hash, same
            # content — so the redundant copy goes rather than being stored
            # twice. Nothing is lost that is not still on disk.
            path.unlink()
            destination = kept
        else:
            path.replace(destination)

        if already:
            log.info("%s was already known; kept at %s", path.name, destination)
            return Accepted(
                book_id=book_id, source=destination, job=None, duplicate=True
            )

        title = path.stem.replace("_", " ").strip() or "Untitled"
        job = self._store.add(destination, title, self._voice, book_id=book_id)
        self._on_queued()
        log.info("queued %s from the watch folder", title)
        return Accepted(
            book_id=book_id, source=destination, job=job, duplicate=False
        )
