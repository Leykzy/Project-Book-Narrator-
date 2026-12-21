"""The watch folder — README §4, Stage 1.

> any book dropped into the watch folder is queued and processed
> automatically ... the engine waits until the file has stopped changing
> (copy finished) before starting, then moves the original into `originals/`.

The behaviour worth pinning is the waiting. Grabbing a file that is still
being copied would hand the pipeline half a book and fail in a way that
looks like a corrupt download, so most of these tests are about a file that
is not finished yet.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from book_narrator_engine.jobs import JobStore, WatchFolder

EPUB = b"PK\x03\x04" + b"pretend epub" * 64


@pytest.fixture()
def setup(tmp_path: Path):
    watch = tmp_path / "Book Narrator Inbox"
    watch.mkdir()
    originals = tmp_path / "originals"
    packages = tmp_path / "packages"
    packages.mkdir()
    store = JobStore(tmp_path / "jobs.db")
    nudges: list[int] = []
    folder = WatchFolder(
        watch,
        originals=originals,
        store=store,
        packages=packages,
        on_queued=lambda: nudges.append(1),
    )
    try:
        yield folder, watch, originals, packages, store, nudges
    finally:
        store.close()


def _drop(watch: Path, name: str = "book.epub", data: bytes = EPUB) -> Path:
    path = watch / name
    path.write_bytes(data)
    return path


def test_a_dropped_book_is_queued_and_the_original_moved(setup):
    folder, watch, originals, _, store, nudges = setup
    _drop(watch)

    # First look only records what it saw: it cannot yet know the copy has
    # finished, so nothing is touched.
    assert folder.scan_once() == []
    assert store.all() == []

    taken = folder.scan_once()
    assert len(taken) == 1
    assert taken[0].duplicate is False
    assert taken[0].book_id == hashlib.sha256(EPUB).hexdigest()

    job = store.all()[0]
    assert job.title == "book"
    assert job.book_id == taken[0].book_id
    assert nudges == [1], "the runner must be told, not left to its poll"

    # Out of the drop zone, into originals, under a name that cannot collide.
    assert list(watch.iterdir()) == []
    moved = Path(job.source_path)
    assert moved.parent == originals.resolve()
    assert moved.read_bytes() == EPUB


def test_a_file_still_being_copied_is_left_alone(setup):
    """The one that matters. A growing file must never be queued."""
    folder, watch, _, _, store, _ = setup
    path = watch / "big.pdf"
    path.write_bytes(b"%PDF-1.7 beginning")

    for _ in range(5):
        assert folder.scan_once() == []
        # Still arriving.
        with open(path, "ab") as fh:
            fh.write(b"more bytes")

    assert store.all() == [], "a half-copied book was queued"
    assert path.is_file(), "and it was taken out of the folder as well"

    # The copy finishes: two unchanged looks and it goes.
    folder.scan_once()
    assert len(folder.scan_once()) == 1
    assert len(store.all()) == 1


def test_an_empty_file_is_never_queued(setup):
    """Windows creates the file before the bytes arrive."""
    folder, watch, _, _, store, _ = setup
    (watch / "placeholder.epub").write_bytes(b"")
    for _ in range(3):
        assert folder.scan_once() == []
    assert store.all() == []


def test_a_book_the_pc_already_has_is_not_queued_again(setup):
    folder, watch, originals, packages, store, _ = setup
    book_id = hashlib.sha256(EPUB).hexdigest()
    (packages / f"{book_id}.narr").write_bytes(b"already packaged")

    _drop(watch)
    folder.scan_once()
    taken = folder.scan_once()

    assert len(taken) == 1 and taken[0].duplicate is True
    assert store.all() == [], "a finished book was queued a second time"
    # Still removed from the folder, or it would be re-examined forever.
    assert list(watch.iterdir()) == []
    assert taken[0].source.is_file()


def test_the_same_book_dropped_twice_queues_once(setup):
    folder, watch, _, _, store, _ = setup
    _drop(watch, "first.epub")
    folder.scan_once()
    folder.scan_once()
    assert len(store.all()) == 1

    # Same bytes, different name.
    _drop(watch, "a-copy.epub")
    folder.scan_once()
    taken = folder.scan_once()

    assert taken[0].duplicate is True
    assert len(store.all()) == 1


def test_only_books_are_picked_up(setup):
    folder, watch, _, _, store, _ = setup
    for name in ("notes.txt", "cover.jpg", "archive.zip", "script.exe"):
        (watch / name).write_bytes(b"not a book")
    folder.scan_once()
    assert folder.scan_once() == []
    assert store.all() == []
    # And they are left exactly where they were.
    assert len(list(watch.iterdir())) == 4


def test_partial_downloads_and_lock_files_are_ignored(setup):
    folder, watch, _, _, _, _ = setup
    (watch / ".hidden.epub").write_bytes(EPUB)
    (watch / "~$locked.pdf").write_bytes(EPUB)
    assert folder.candidates() == []


def test_folders_are_not_walked(setup):
    folder, watch, _, _, store, _ = setup
    nested = watch / "a folder of books"
    nested.mkdir()
    (nested / "inside.epub").write_bytes(EPUB)

    folder.scan_once()
    assert folder.scan_once() == []
    assert store.all() == []


def test_a_missing_folder_is_not_an_error(tmp_path):
    """The engine may start before the folder exists."""
    store = JobStore(tmp_path / "jobs.db")
    try:
        folder = WatchFolder(
            tmp_path / "not there yet",
            originals=tmp_path / "originals",
            store=store,
            packages=tmp_path / "packages",
        )
        assert folder.scan_once() == []
    finally:
        store.close()


def test_a_book_removed_before_it_settled_is_forgotten(setup):
    """Dropped in, then dragged out again before the engine took it."""
    folder, watch, _, _, store, _ = setup
    path = _drop(watch)
    folder.scan_once()
    path.unlink()

    assert folder.scan_once() == []
    assert store.all() == []
    # And a later file at the same path starts its wait over rather than
    # being taken immediately on the strength of the old sighting.
    _drop(watch)
    assert folder.scan_once() == []
    assert len(folder.scan_once()) == 1


def test_the_same_book_is_not_stored_twice_in_originals(setup):
    """book_id is the file's hash, so two drops of one book are one book.

    Keeping both would leave identical copies piling up in originals every
    time the same file was dropped again.
    """
    folder, watch, originals, _, store, _ = setup
    _drop(watch, "republic.epub")
    folder.scan_once()
    folder.scan_once()

    _drop(watch, "republic (1).epub")
    folder.scan_once()
    taken = folder.scan_once()

    assert taken[0].duplicate is True
    assert len(list(originals.iterdir())) == 1, "a second identical copy was kept"
    # And the one that remains is the real book, pointed at by the job.
    kept = list(originals.iterdir())[0]
    assert kept.read_bytes() == EPUB
    assert Path(store.all()[0].source_path) == kept.resolve()
