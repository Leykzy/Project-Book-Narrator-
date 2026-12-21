"""The worker that drains the queue.

One background thread, one job at a time, the six stages in order. The
pipeline itself is injected as a [Pipeline] so this file can be tested in
milliseconds against a stub — the real one loads Kokoro and takes hours, which
is not a thing to put inside a unit test.

Cancellation is cooperative. Stage 5 is the only stage long enough to matter,
and it checks the flag between chapters, so pausing a book takes at most one
chapter rather than killing a half-written Opus file.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .store import Job, JobStore, Stage, Status

#: Called by a stage to say where it is. (done, total, detail)
Report = Callable[[int, int, str], None]


class Cancelled(Exception):
    """Raised inside a stage when the job was paused or the engine stopped."""


@dataclass
class StageResult:
    book_id: str | None = None
    detail: str = ""


class Pipeline(Protocol):
    """What the runner needs from the engine, and nothing more.

    Each method runs one stage and may call [report] as often as it likes.
    Returning a book_id from ingest is how the rest of the run finds its
    working directory.
    """

    def ingest(self, job: Job, report: Report) -> StageResult: ...
    def extract(self, job: Job, report: Report) -> StageResult: ...
    def segment(self, job: Job, report: Report) -> StageResult: ...
    def figures(self, job: Job, report: Report) -> StageResult: ...
    def voice(self, job: Job, report: Report) -> StageResult: ...
    def package(self, job: Job, report: Report) -> StageResult: ...


class JobRunner:
    def __init__(
        self,
        store: JobStore,
        pipeline: Pipeline,
        on_change: Callable[[Job], None] | None = None,
        poll_seconds: float = 0.5,
    ) -> None:
        self._store = store
        self._pipeline = pipeline
        self._on_change = on_change or (lambda _job: None)
        self._poll = poll_seconds

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        #: Set when the job currently running should stop at its next
        #: checkpoint. Cleared when a new job starts.
        self._pause_current = threading.Event()
        self._current_id: int | None = None
        #: Guards every decision about whether a job is pausing, paused or
        #: running, together with the write that records it. Checking the
        #: flag and writing the status are two steps, and `pause`, `resume`
        #: and the worker's own unwinding all do both from different threads.
        #:
        #: Re-entrant because `pause` reads `current_job_id`, which takes it.
        #:
        #: Lock order is always runner-lock then store-lock, never the
        #: reverse: `report` touches only the store, so the two cannot
        #: deadlock against each other.
        self._lock = threading.RLock()

    # ---- lifecycle -------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        # Anything left `running` belongs to a process that is no longer here.
        for job in self._store.reclaim_running():
            self._on_change(job)
        self._thread = threading.Thread(
            target=self._loop, name="job-runner", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> bool:
        """Ask the loop to finish. False if a job is still mid-stage."""
        self._stop.set()
        self._pause_current.set()
        self._wake.set()
        t = self._thread
        if t is not None:
            t.join(timeout=timeout)
        self._thread = None
        return t is None or not t.is_alive()

    def nudge(self) -> None:
        """Tell the loop there may be work, instead of waiting for the poll."""
        self._wake.set()

    @property
    def current_job_id(self) -> int | None:
        with self._lock:
            return self._current_id

    def pause(self, job_id: int) -> Job | None:
        """Pause a job. If it is running, it stops at the next checkpoint."""
        with self._lock:
            job = self._store.get(job_id)
            if job is None or job.status in (Status.DONE, Status.FAILED):
                return job
            if self.current_job_id == job_id:
                self._pause_current.set()
                # Written now, not when the stage yields: stage 5 checks only
                # between chapters, so this is the difference between a button
                # that responds and one that appears dead for three minutes.
                return self._store.update(job_id, status=Status.PAUSING)
            return self._store.update(job_id, status=Status.PAUSED)

    def resume(self, job_id: int) -> Job | None:
        with self._lock:
            job = self._store.get(job_id)
            if job is None:
                return None
            if job.status is Status.PAUSING:
                # Still running; calling off the pause is enough.
                self._pause_current.clear()
                return self._store.update(job_id, status=Status.RUNNING)
            if job.status is not Status.PAUSED:
                # Neither pausing nor paused, so there is nothing to resume —
                # but clear the flag anyway. A pause request can be left set
                # after the worker restarted the job and wrote RUNNING over
                # the top of it, and leaving it set meant this job paused
                # itself at the next checkpoint with no one to resume it.
                self._pause_current.clear()
                return job
            updated = self._store.update(job_id, status=Status.QUEUED)
        self.nudge()
        return updated

    # ---- the loop --------------------------------------------------------

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._store.next_queued()
                if job is None:
                    self._wake.wait(self._poll)
                    self._wake.clear()
                    continue
                self._run(job)
            except Exception:  # noqa: BLE001
                # Nothing may escape this loop. If it does the thread dies and
                # the engine goes on answering its API while quietly never
                # processing another book again — the worst failure this
                # component has, because it looks exactly like "idle".
                #
                # _run already handles anything a stage throws; this catches
                # the narrower case of the store itself failing, including
                # inside _run's own error handling.
                logging.getLogger(__name__).exception(
                    "job runner loop error; continuing"
                )
                self._wake.wait(self._poll)
                self._wake.clear()

    def _run(self, job: Job) -> None:
        with self._lock:
            self._current_id = job.id
        self._pause_current.clear()

        current = self._store.update(job.id, status=Status.RUNNING, error="")
        if current is not None:
            self._on_change(current)

        stages: list[tuple[Stage, Callable[[Job, Report], StageResult]]] = [
            (Stage.INGEST, self._pipeline.ingest),
            (Stage.EXTRACT, self._pipeline.extract),
            (Stage.SEGMENT, self._pipeline.segment),
            (Stage.FIGURES, self._pipeline.figures),
            (Stage.VOICE, self._pipeline.voice),
            (Stage.PACKAGE, self._pipeline.package),
        ]

        try:
            for stage, run in stages:
                self._checkpoint()
                current = self._store.update(
                    job.id, stage=stage, stage_detail="", done_units=0, total_units=0
                )
                if current is not None:
                    self._on_change(current)

                def report(done: int, total: int, detail: str = "") -> None:
                    # A stage reporting progress is also the natural moment to
                    # notice a pause, so a long stage needs no extra wiring.
                    self._checkpoint()
                    updated = self._store.update(
                        job.id,
                        done_units=done,
                        total_units=total,
                        stage_detail=detail,
                    )
                    if updated is not None:
                        self._on_change(updated)

                fresh = self._store.get(job.id)
                result = run(fresh or job, report)

                if result.book_id:
                    self._store.update(job.id, book_id=result.book_id)
                if result.detail:
                    self._store.update(job.id, stage_detail=result.detail)

            done = self._store.update(
                job.id, status=Status.DONE, stage=Stage.PACKAGE, done_units=1,
                total_units=1, stage_detail="Ready",
            )
            if done is not None:
                self._on_change(done)

        except Cancelled:
            # Paused, or the engine is shutting down. Either way the job goes
            # back on the board rather than being marked failed.
            #
            # The flag is re-read HERE rather than assumed, because a pause
            # can be called off while this unwinding is in flight: resume()
            # writes RUNNING, and a blind `status = PAUSED` then overwrote it
            # a moment later, leaving a job parked in PAUSED after the user
            # had already pressed Resume. Nothing was watching to start it
            # again, so it sat there until it was resumed a second time.
            # Under the lock, so resume() cannot slip between reading the
            # flag and writing the status and have its RUNNING overwritten.
            with self._lock:
                if self._stop.is_set() or not self._pause_current.is_set():
                    status = Status.QUEUED
                else:
                    status = Status.PAUSED
                paused = self._store.update(job.id, status=status)
            if paused is not None:
                self._on_change(paused)
        except Exception as e:  # noqa: BLE001 - the whole point is to not die
            failed = self._store.update(
                job.id, status=Status.FAILED, error=f"{type(e).__name__}: {e}"
            )
            if failed is not None:
                self._on_change(failed)
        finally:
            with self._lock:
                self._current_id = None

    def _checkpoint(self) -> None:
        if self._pause_current.is_set() or self._stop.is_set():
            raise Cancelled()
