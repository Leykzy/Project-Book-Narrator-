"""The processing queue — component C in README §2.

One book at a time, in order, resumable after a crash. Serial is not a
simplification: §5's whole memory plan rests on one heavy model being in RAM at
a time, so running two books at once would defeat the only reason 16 GB is
enough.

The queue is SQLite rather than in-memory because the engine is expected to be
killed mid-book — a laptop lid closes, Windows reboots for an update — and a
nine-hour synthesis that forgets where it was is worse than no queue at all.
Every stage transition is committed before the work starts, so a job that was
`running` when the process died is visible as exactly that on restart.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path


class Stage(str, Enum):
    """The six stages of README §4, in order."""

    INGEST = "ingest"
    EXTRACT = "extract"
    SEGMENT = "segment"
    FIGURES = "figures"
    VOICE = "voice"
    PACKAGE = "package"

    @property
    def number(self) -> int:
        return list(Stage).index(self) + 1

    @property
    def label(self) -> str:
        return {
            Stage.INGEST: "Ingest",
            Stage.EXTRACT: "Extract",
            Stage.SEGMENT: "Clean",
            Stage.FIGURES: "Figures",
            Stage.VOICE: "Voice",
            Stage.PACKAGE: "Package",
        }[self]


STAGES = list(Stage)


class Status(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    #: Pause requested, but the stage has not reached a checkpoint yet.
    #: Stage 5 only yields between chapters, which can be minutes away, and a
    #: Pause button that reports "running" for three minutes looks broken.
    PAUSING = "pausing"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source_path  TEXT NOT NULL,
    title        TEXT NOT NULL,
    book_id      TEXT,
    voice        TEXT NOT NULL,
    status       TEXT NOT NULL,
    stage        TEXT NOT NULL,
    stage_detail TEXT NOT NULL DEFAULT '',
    done_units   INTEGER NOT NULL DEFAULT 0,
    total_units  INTEGER NOT NULL DEFAULT 0,
    error        TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    finished_at  TEXT
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs (status, id);
"""


@dataclass
class Job:
    id: int
    source_path: str
    title: str
    book_id: str | None
    voice: str
    status: Status
    stage: Stage
    stage_detail: str
    done_units: int
    total_units: int
    error: str | None
    created_at: str
    updated_at: str
    finished_at: str | None

    @property
    def fraction(self) -> float:
        """How far through the whole book, 0..1.

        Each stage is one slot, and progress within the running stage fills
        its slot. Crude, and honest about being crude: the real cost is almost
        entirely stage 5, so a bar weighted by stage count understates the
        middle and races at the end. The screen shows "Step 5 of 6" alongside
        it for the number that actually means something.
        """
        base = STAGES.index(self.stage) / len(STAGES)
        within = (
            (self.done_units / self.total_units) if self.total_units > 0 else 0.0
        )
        return min(1.0, base + within / len(STAGES))

    def to_json(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "book_id": self.book_id,
            "voice": self.voice,
            "status": self.status.value,
            "stage": self.stage.value,
            "stage_number": self.stage.number,
            "stage_label": self.stage.label,
            "stage_detail": self.stage_detail,
            "done_units": self.done_units,
            "total_units": self.total_units,
            "fraction": round(self.fraction, 4),
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "finished_at": self.finished_at,
        }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    """Thread-safe by a mutex, because two threads genuinely do write here.

    The runner owns one thread and FastAPI serves every mutating endpoint
    (`add`, `pause`, `resume`, `retry`, `delete`) from its own threadpool, so
    `check_same_thread=False` alone was not enough. `sqlite3` opens an implicit
    transaction on the first write and `commit()` ends whatever transaction the
    CONNECTION has open — not the one your thread started. Two interleaved
    writers therefore produced:

        A: execute(UPDATE)   -> implicit BEGIN
        B: execute(UPDATE)   -> joins A's transaction
        B: commit()          -> commits both
        A: commit()          -> OperationalError: cannot commit -
                                no transaction is active

    which surfaced as a 1-in-5 flake in `test_calling_off_a_pause_leaves_the
    _job_running` and, in the engine proper, would have come out of a progress
    report and marked a running book FAILED. One lock, held across each
    statement and its commit, removes the interleaving entirely.

    `RLock`, not `Lock`: several methods call each other (`add` and `update`
    both finish by calling `get`, `reclaim_running` calls `requeue` calls
    `update`), and a plain lock would deadlock on the re-entry.
    """

    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ---- writing ---------------------------------------------------------

    def add(
        self,
        source_path: Path,
        title: str,
        voice: str,
        book_id: str | None = None,
    ) -> Job:
        """Queue a book.

        [book_id] is normally filled in by the ingest stage, which is the
        first thing that hashes the file. A phone upload already knows it —
        `book_id` IS the SHA-256 of the file, and the server computes it
        while receiving the bytes — so passing it here lets the phone poll
        `/books/{id}/status` straight away instead of waiting for stage 1 to
        finish before its own upload becomes findable.
        """
        now = _now()
        # Absolute, always. A relative path is resolved against the working
        # directory of whatever process happens to read it later, and the
        # queue outlives the process that filled it: a job added while the
        # engine ran from one directory failed with FileNotFoundError when it
        # was retried after a restart from another. The book had not moved.
        source_path = Path(source_path).resolve()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO jobs (source_path, title, voice, book_id, status, "
                "stage, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(source_path),
                    title,
                    voice,
                    book_id,
                    Status.QUEUED.value,
                    Stage.INGEST.value,
                    now,
                    now,
                ),
            )
            self._db.commit()
            # Inside the lock: `lastrowid` is only meaningful until another
            # thread inserts, and the read must see this insert, not a later
            # one.
            job = self.get(int(cur.lastrowid))
        assert job is not None
        return job

    def update(
        self,
        job_id: int,
        *,
        status: Status | None = None,
        stage: Stage | None = None,
        stage_detail: str | None = None,
        done_units: int | None = None,
        total_units: int | None = None,
        book_id: str | None = None,
        error: str | None = None,
    ) -> Job | None:
        sets: list[str] = ["updated_at = ?"]
        args: list[object] = [_now()]

        for column, value in (
            ("status", status.value if status else None),
            ("stage", stage.value if stage else None),
            ("stage_detail", stage_detail),
            ("done_units", done_units),
            ("total_units", total_units),
            ("book_id", book_id),
            ("error", error),
        ):
            if value is not None:
                sets.append(f"{column} = ?")
                args.append(value)

        if status in (Status.DONE, Status.FAILED):
            sets.append("finished_at = ?")
            args.append(_now())

        args.append(job_id)
        with self._lock:
            self._db.execute(
                f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", args
            )
            self._db.commit()
            return self.get(job_id)

    def delete(self, job_id: int) -> bool:
        with self._lock:
            n = self._db.execute(
                "DELETE FROM jobs WHERE id = ?", (job_id,)
            ).rowcount
            self._db.commit()
        return n > 0

    def requeue(self, job_id: int) -> Job | None:
        """Send a failed or paused job back to the queue, from the top.

        Deliberately not "resume from the stage it died in": a stage that
        crashed may have left half-written output, and the stages are cheap
        relative to stage 5 anyway. Stage 5 itself skips chapters that
        already have audio, so a re-run of a part-synthesised book is not the
        disaster it looks like.
        """
        return self.update(
            job_id,
            status=Status.QUEUED,
            stage=Stage.INGEST,
            stage_detail="",
            done_units=0,
            total_units=0,
            error="",
        )

    # ---- reading ---------------------------------------------------------

    # Reads take the lock too. They share the connection with the writers, so
    # an unlocked read can land between another thread's `execute` and its
    # `commit` and see a row that is not committed yet.

    def get(self, job_id: int) -> Job | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return None if row is None else _job(row)

    def all(self) -> list[Job]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM jobs ORDER BY id").fetchall()
        return [_job(r) for r in rows]

    def active(self) -> list[Job]:
        """Everything not finished — what the Processing screen lists."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM jobs WHERE status IN (?, ?, ?, ?) ORDER BY id",
                (
                    Status.QUEUED.value,
                    Status.RUNNING.value,
                    Status.PAUSING.value,
                    Status.PAUSED.value,
                ),
            ).fetchall()
        return [_job(r) for r in rows]

    def by_book_id(self, book_id: str) -> Job | None:
        """The most recent job for a book, for `/books/{id}/status`.

        Most recent rather than first: a book can be sent again after a
        failure, and what the phone wants to know is how the current attempt
        is going, not how an abandoned one went.
        """
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM jobs WHERE book_id = ? ORDER BY id DESC LIMIT 1",
                (book_id,),
            ).fetchone()
        return None if row is None else _job(row)

    def next_queued(self) -> Job | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM jobs WHERE status = ? ORDER BY id LIMIT 1",
                (Status.QUEUED.value,),
            ).fetchone()
        return None if row is None else _job(row)

    def reclaim_running(self) -> list[Job]:
        """Called at startup. Anything still `running` died with the process.

        Put back in the queue rather than marked failed: the machine going to
        sleep is not the book's fault, and silently losing a night of
        synthesis because of a Windows update would be the worst possible
        behaviour.
        """
        # The whole scan-then-requeue is one critical section: a job that
        # starts running between the SELECT and the requeue would otherwise be
        # dragged back to the queue under the worker's feet.
        with self._lock:
            stranded = [
                _job(r)
                for r in self._db.execute(
                    "SELECT * FROM jobs WHERE status IN (?, ?)",
                    (Status.RUNNING.value, Status.PAUSING.value),
                ).fetchall()
            ]
            for job in stranded:
                self.requeue(job.id)
        return stranded


def _job(row: sqlite3.Row) -> Job:
    return Job(
        id=row["id"],
        source_path=row["source_path"],
        title=row["title"],
        book_id=row["book_id"],
        voice=row["voice"],
        status=Status(row["status"]),
        stage=Stage(row["stage"]),
        stage_detail=row["stage_detail"] or "",
        done_units=row["done_units"],
        total_units=row["total_units"],
        error=row["error"] or None,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
    )
