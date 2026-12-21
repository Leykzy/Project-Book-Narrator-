"""The processing queue, its runner, and the engine API.

The pipeline is stubbed throughout. The real one loads Kokoro and takes hours
per book, which is not a thing that belongs inside a unit test — what needs
testing here is the ordering, the crash recovery and the pausing, all of which
are indifferent to what a stage actually does.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from book_narrator_engine.jobs import (
    Broadcaster,
    Cancelled,
    Job,
    JobRunner,
    JobStore,
    Report,
    Stage,
    StageResult,
    Status,
    create_app,
)
from book_narrator_engine.sync.store import SyncStore

API = "/api/v1"
BOOK_ID = "c" * 64

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "shared" / "schemas" / "examples" / "manifest.example.json"
)


class StubPipeline:
    """Records the stages it was asked to run, in order."""

    def __init__(self, *, fail_on: Stage | None = None, block_on: Stage | None = None):
        self.seen: list[Stage] = []
        self.fail_on = fail_on
        self.block_on = block_on
        #: Set by the test to let a blocked stage proceed.
        self.release = threading.Event()
        self.entered = threading.Event()
        #: Whether the blocked stage keeps calling `report`. Clearing it parks
        #: the stage, which matters because `report` is where the runner's
        #: pause checkpoint lives: a test that wants to observe PAUSING has to
        #: be able to stop the stage reaching a checkpoint underneath it.
        self.reporting = threading.Event()
        self.reporting.set()
        #: Set once the stage has noticed `reporting` is clear and is idling.
        self.parked = threading.Event()

    def _stage(self, stage: Stage, job: Job, report: Report) -> StageResult:
        self.seen.append(stage)
        if self.fail_on is stage:
            raise RuntimeError("stage blew up")
        if self.block_on is stage:
            self.entered.set()
            # Blocks until the test releases it, rather than for a fixed
            # number of iterations: a bounded loop could finish before a
            # pause landed, which made the pause test race.
            i = 0
            while not self.release.wait(0.01):
                if not self.reporting.is_set():
                    self.parked.set()
                    continue
                self.parked.clear()
                report(i, 1_000_000, f"unit {i}")
                i += 1
        return StageResult(book_id=BOOK_ID if stage is Stage.INGEST else None)

    def ingest(self, job, report):
        return self._stage(Stage.INGEST, job, report)

    def extract(self, job, report):
        return self._stage(Stage.EXTRACT, job, report)

    def segment(self, job, report):
        return self._stage(Stage.SEGMENT, job, report)

    def figures(self, job, report):
        return self._stage(Stage.FIGURES, job, report)

    def voice(self, job, report):
        return self._stage(Stage.VOICE, job, report)

    def package(self, job, report):
        return self._stage(Stage.PACKAGE, job, report)


# Generous on purpose. These tests are about ordering and recovery, not
# speed, and a 5s budget made two of them flake on a cold first run while the
# imports were still warming up. A passing test finishes in milliseconds
# either way; only a genuine hang waits this long.
def _park(pipeline: StubPipeline) -> None:
    """Stop the blocked stage reporting, and wait until it really has stopped.

    `report` is the runner's pause checkpoint. Without this, a test that
    pauses and then asserts PAUSING is asserting one of two legitimate
    outcomes: if the stage happens to report in between, the job reaches the
    checkpoint and is genuinely PAUSED, and a following `resume` correctly
    re-queues it rather than returning it to RUNNING. That is the runner
    behaving properly, so the determinism belongs in the test, not in a
    loosened assertion.
    """
    pipeline.reporting.clear()
    assert pipeline.parked.wait(10), "the blocked stage never stopped reporting"


def _wait(predicate, timeout=20.0, interval=0.01):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


@pytest.fixture()
def store(tmp_path: Path) -> JobStore:
    s = JobStore(tmp_path / "jobs.db")
    yield s
    s.close()


@pytest.fixture()
def book(tmp_path: Path) -> Path:
    src = tmp_path / "A Book.epub"
    src.write_bytes(b"not really an epub")
    return src


# ---- the store -----------------------------------------------------------


def test_a_new_job_starts_queued_at_stage_one(store, book):
    job = store.add(book, "A Book", "bm_daniel")
    assert job.status is Status.QUEUED
    assert job.stage is Stage.INGEST
    assert job.fraction == 0.0


def test_jobs_come_out_in_the_order_they_went_in(store, book):
    for i in range(3):
        store.add(book, f"Book {i}", "bm_daniel")
    assert [j.title for j in store.all()] == ["Book 0", "Book 1", "Book 2"]
    assert store.next_queued().title == "Book 0"


def test_fraction_advances_with_the_stage(store, book):
    job = store.add(book, "A Book", "bm_daniel")
    store.update(job.id, stage=Stage.VOICE, done_units=0, total_units=10)
    # Stage 5 of 6 means four stages are behind us.
    assert store.get(job.id).fraction == pytest.approx(4 / 6)
    store.update(job.id, done_units=5, total_units=10)
    assert store.get(job.id).fraction == pytest.approx(4 / 6 + 0.5 / 6)


def test_a_job_that_was_running_when_the_process_died_is_requeued(store, book):
    job = store.add(book, "A Book", "bm_daniel")
    store.update(job.id, status=Status.RUNNING, stage=Stage.VOICE, done_units=7)

    # A new JobStore over the same file is what a restart looks like.
    reclaimed = store.reclaim_running()

    assert [j.id for j in reclaimed] == [job.id]
    after = store.get(job.id)
    assert after.status is Status.QUEUED, "a Windows update must not lose the book"
    assert after.stage is Stage.INGEST
    assert after.done_units == 0


def test_active_excludes_finished_work(store, book):
    a = store.add(book, "Done", "bm_daniel")
    b = store.add(book, "Waiting", "bm_daniel")
    store.update(a.id, status=Status.DONE)
    assert [j.title for j in store.active()] == ["Waiting"]


def test_finishing_stamps_a_time(store, book):
    job = store.add(book, "A Book", "bm_daniel")
    assert store.get(job.id).finished_at is None
    store.update(job.id, status=Status.DONE)
    assert store.get(job.id).finished_at is not None


# ---- the runner ----------------------------------------------------------


def test_the_runner_walks_all_six_stages_in_order(store, book):
    pipeline = StubPipeline()
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert _wait(lambda: store.get(job.id).status is Status.DONE)
    finally:
        runner.stop()

    assert pipeline.seen == list(Stage)
    done = store.get(job.id)
    assert done.book_id == BOOK_ID
    assert done.fraction == pytest.approx(1.0)


def test_a_stage_that_throws_fails_the_job_and_keeps_the_runner_alive(store, book):
    pipeline = StubPipeline(fail_on=Stage.SEGMENT)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    first = store.add(book, "Bad", "bm_daniel")
    runner.start()
    try:
        assert _wait(lambda: store.get(first.id).status is Status.FAILED)
        failed = store.get(first.id)
        assert failed.stage is Stage.SEGMENT
        assert "stage blew up" in failed.error

        # The queue must keep moving: one bad book is not the end of the night.
        pipeline.fail_on = None
        second = store.add(book, "Good", "bm_daniel")
        runner.nudge()
        assert _wait(lambda: store.get(second.id).status is Status.DONE)
    finally:
        runner.stop()


def test_books_are_processed_one_at_a_time(store, book):
    """README §5: one heavy model in RAM at a time is the whole memory plan."""
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    first = store.add(book, "First", "bm_daniel")
    second = store.add(book, "Second", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20), "first job never reached stage 5"
        assert store.get(second.id).status is Status.QUEUED
        assert runner.current_job_id == first.id
        pipeline.release.set()
        assert _wait(lambda: store.get(second.id).status is Status.DONE)
    finally:
        runner.stop()


def test_pausing_a_running_job_stops_it_at_a_checkpoint(store, book):
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        runner.pause(job.id)
        assert _wait(lambda: store.get(job.id).status is Status.PAUSED)
        # It stopped inside stage 5, not at the end of the book.
        assert store.get(job.id).stage is Stage.VOICE
        assert Stage.PACKAGE not in pipeline.seen
    finally:
        pipeline.release.set()
        runner.stop()


def test_pause_is_visible_immediately_not_at_the_checkpoint(store, book):
    """Stage 5 yields only between chapters, which can be minutes.

    Without a distinct PAUSING state the desktop's Pause button reports
    "running" for the whole of that, and looks broken.
    """
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        _park(pipeline)
        runner.pause(job.id)
        # Right now, before the stage has had any chance to yield.
        assert store.get(job.id).status is Status.PAUSING
        # And once it is allowed to reach a checkpoint, it really pauses.
        pipeline.reporting.set()
        assert _wait(lambda: store.get(job.id).status is Status.PAUSED)
    finally:
        pipeline.release.set()
        runner.stop()


def test_calling_off_a_pause_leaves_the_job_running(store, book):
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        # Parked, so the pause cannot actually land before it is called off —
        # which is the case this test is about.
        _park(pipeline)
        runner.pause(job.id)
        assert store.get(job.id).status is Status.PAUSING
        runner.resume(job.id)
        assert store.get(job.id).status is Status.RUNNING
        # And it really did keep going rather than stopping at the checkpoint.
        pipeline.reporting.set()
        pipeline.release.set()
        assert _wait(lambda: store.get(job.id).status is Status.DONE)
    finally:
        pipeline.release.set()
        runner.stop()


def test_a_job_stranded_mid_pause_is_also_reclaimed(store, book):
    job = store.add(book, "A Book", "bm_daniel")
    store.update(job.id, status=Status.PAUSING, stage=Stage.VOICE)
    assert [j.id for j in store.reclaim_running()] == [job.id]
    assert store.get(job.id).status is Status.QUEUED


def test_a_paused_job_resumes(store, book):
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        runner.pause(job.id)
        assert _wait(lambda: store.get(job.id).status is Status.PAUSED)

        pipeline.release.set()
        runner.resume(job.id)
        assert _wait(lambda: store.get(job.id).status is Status.DONE)
    finally:
        runner.stop()


def test_pausing_a_queued_job_does_not_need_the_runner(store, book):
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    first = store.add(book, "First", "bm_daniel")
    second = store.add(book, "Second", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        runner.pause(second.id)
        assert store.get(second.id).status is Status.PAUSED
        pipeline.release.set()
        assert _wait(lambda: store.get(first.id).status is Status.DONE)
        # Still paused: finishing the first book must not start a paused one.
        time.sleep(0.2)
        assert store.get(second.id).status is Status.PAUSED
    finally:
        runner.stop()


def test_progress_is_reported_while_a_stage_runs(store, book):
    pipeline = StubPipeline(block_on=Stage.VOICE)
    seen: list[int] = []
    runner = JobRunner(
        store, pipeline, on_change=lambda j: seen.append(j.done_units),
        poll_seconds=0.01,
    )
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        assert _wait(lambda: max(seen, default=0) > 2)
        assert store.get(job.id).stage_detail.startswith("unit ")
    finally:
        pipeline.release.set()
        runner.stop()


# ---- the API -------------------------------------------------------------


def _write_narr(path: Path) -> None:
    manifest = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    manifest["book_id"] = BOOK_ID
    manifest["chapters"] = [
        {"n": 1, "id": "ch_001", "title": "One", "kind": "body",
         "duration_ms": 1000, "sentence_count": 2}
    ]
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("content/ch_001.json", "{}")
        zf.writestr("audio/ch_001.opus", b"x")


@pytest.fixture()
def client(tmp_path: Path):
    packages = tmp_path / "packages"
    packages.mkdir()
    _write_narr(packages / f"{BOOK_ID}.narr")

    jobs = JobStore(tmp_path / "jobs.db")
    sync = SyncStore(db_path=tmp_path / "sync.db", packages_dir=packages)
    pipeline = StubPipeline()
    bus = Broadcaster()
    runner = JobRunner(jobs, pipeline, on_change=bus.publish, poll_seconds=0.01)
    app = create_app(
        jobs=jobs, runner=runner, sync_store=sync,
        originals=tmp_path / "originals", broadcaster=bus,
    )
    with TestClient(app) as c:
        yield c, jobs, runner, pipeline, tmp_path
    runner.stop()
    jobs.close()
    sync.close()


def test_status_counts_what_the_sidebar_shows(client):
    c, jobs, *_ = client
    body = c.get(f"{API}/status").json()
    assert body["running"] is True
    assert body["ready"] == 1
    assert body["queued"] == 0


def test_voices_are_the_ones_that_exist(client):
    c, *_ = client
    ids = [v["id"] for v in c.get(f"{API}/voices").json()["voices"]]
    assert "bm_daniel" in ids and "bm_lewis" in ids


def test_books_come_from_the_packages(client):
    c, *_ = client
    books = c.get(f"{API}/books").json()["books"]
    assert len(books) == 1
    assert books[0]["book_id"] == BOOK_ID
    assert books[0]["chapters_with_audio"] == 1


def test_adding_a_book_copies_it_into_originals_and_queues_it(client, tmp_path):
    c, jobs, _, _, root = client
    src = tmp_path / "Sun Tzu.epub"
    src.write_bytes(b"epub")
    r = c.post(f"{API}/jobs", json={"path": str(src), "voice": "bm_lewis"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["title"] == "Sun Tzu"
    assert body["voice"] == "bm_lewis"
    # Copied, so unplugging the USB stick it came from cannot break the queue.
    assert (root / "originals" / "Sun Tzu.epub").is_file()


@pytest.mark.parametrize(
    "name,payload_extra,expected",
    [
        ("missing file", {"path": "nowhere.epub"}, 400),
        ("wrong type", {"path": "notes.txt"}, 400),
    ],
)
def test_adding_rubbish_is_refused(client, tmp_path, name, payload_extra, expected):
    c, *_ = client
    if name == "wrong type":
        p = tmp_path / "notes.txt"
        p.write_text("hello")
        payload_extra = {"path": str(p)}
    assert c.post(f"{API}/jobs", json=payload_extra).status_code == expected


def test_an_unknown_voice_is_refused(client, tmp_path):
    c, *_ = client
    src = tmp_path / "Book.epub"
    src.write_bytes(b"epub")
    r = c.post(f"{API}/jobs", json={"path": str(src), "voice": "bm_nobody"})
    assert r.status_code == 400


def test_a_running_job_cannot_be_deleted(client, tmp_path):
    c, jobs, runner, pipeline, _ = client
    pipeline.block_on = Stage.VOICE
    src = tmp_path / "Book.epub"
    src.write_bytes(b"epub")
    job_id = c.post(f"{API}/jobs", json={"path": str(src)}).json()["id"]
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        assert c.delete(f"{API}/jobs/{job_id}").status_code == 409
    finally:
        pipeline.release.set()


def test_retry_puts_a_failed_job_back_at_stage_one(client, tmp_path):
    c, jobs, *_ = client
    src = tmp_path / "Book.epub"
    src.write_bytes(b"epub")
    job_id = c.post(f"{API}/jobs", json={"path": str(src)}).json()["id"]
    jobs.update(job_id, status=Status.FAILED, stage=Stage.VOICE, error="boom")

    body = c.post(f"{API}/jobs/{job_id}/retry").json()
    assert body["status"] == "queued"
    assert body["stage"] == "ingest"
    assert not body["error"]


def test_deleting_a_book_removes_the_package(client, tmp_path):
    c, *_ = client
    assert c.delete(f"{API}/books/{BOOK_ID}").status_code == 200
    assert c.get(f"{API}/books").json()["books"] == []


def test_unknown_ids_are_404(client):
    c, *_ = client
    assert c.get(f"{API}/jobs/999").status_code == 404
    assert c.delete(f"{API}/books/{'d' * 64}").status_code == 404


def test_the_socket_opens_with_the_whole_board(client, tmp_path):
    c, *_ = client
    src = tmp_path / "Book.epub"
    src.write_bytes(b"epub")
    c.post(f"{API}/jobs", json={"path": str(src)})
    with c.websocket_connect("/ws/jobs") as ws:
        first = ws.receive_json()
        # A window opening mid-book must not wait for the next tick to show
        # anything.
        assert [j["title"] for j in first["jobs"]] == ["Book"]


# ---- thread safety -------------------------------------------------------
#
# The runner owns a thread and FastAPI serves every mutating endpoint from its
# own threadpool, so two threads really do write to one sqlite3 connection.
# `sqlite3` opens an implicit transaction on the first write and `commit()`
# ends whatever transaction the CONNECTION has open, so interleaved writers
# produced "cannot commit - no transaction is active". It surfaced as a
# 1-in-5 flake in the pause tests; in the engine it would have come out of a
# progress report and marked a running book FAILED.


def test_concurrent_writers_do_not_break_each_others_commits(store, book):
    jobs = [store.add(book, f"Book {i}", "bm_daniel") for i in range(4)]
    errors: list[BaseException] = []
    start = threading.Barrier(len(jobs))

    def hammer(job_id: int) -> None:
        try:
            start.wait(timeout=10)
            for i in range(150):
                store.update(job_id, done_units=i, total_units=150)
        except BaseException as e:  # noqa: BLE001 - the test is what it caught
            errors.append(e)

    threads = [
        threading.Thread(target=hammer, args=(j.id,), daemon=True) for j in jobs
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors, f"concurrent writes raised: {errors[0]!r}"
    # Every writer's last write landed, so nobody's work was lost either.
    for j in jobs:
        assert store.get(j.id).done_units == 149


def test_a_pause_racing_a_progress_report_is_safe(store, book):
    """The exact shape of the original flake, run until it would have failed.

    The stub reports every 10ms from the runner thread while this thread
    pauses and resumes from the outside. Before the lock, one of these
    iterations would raise out of `report`, be caught by `_run`'s blanket
    handler, and mark the book FAILED.
    """
    pipeline = StubPipeline(block_on=Stage.VOICE)
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    job = store.add(book, "A Book", "bm_daniel")
    runner.start()
    try:
        assert pipeline.entered.wait(20)
        for _ in range(60):
            runner.pause(job.id)
            runner.resume(job.id)
            assert store.get(job.id).status is not Status.FAILED

        pipeline.release.set()
        assert _wait(lambda: store.get(job.id).status is Status.DONE)
    finally:
        pipeline.release.set()
        runner.stop()


def test_the_runner_thread_survives_a_store_that_throws(store, book):
    """A broken store must not silently stop the queue forever.

    The runner used to call `store.update` from inside its own `except`
    blocks, outside any try. A failure there escaped `_run`, escaped `_loop`,
    and killed the thread — leaving an engine that answers its API normally
    and never processes another book.
    """
    store.add(book, "A Book", "bm_daniel")

    calls = {"n": 0}
    real_next_queued = store.next_queued

    def exploding_next_queued():
        calls["n"] += 1
        if calls["n"] <= 3:
            raise sqlite3.OperationalError("cannot commit - no transaction is active")
        return real_next_queued()

    store.next_queued = exploding_next_queued

    pipeline = StubPipeline()
    runner = JobRunner(store, pipeline, poll_seconds=0.01)
    runner.start()
    try:
        # It got past the exploding calls and did the work anyway.
        assert _wait(lambda: calls["n"] > 3)
        assert _wait(lambda: Stage.PACKAGE in pipeline.seen)
        assert runner._thread is not None and runner._thread.is_alive()
    finally:
        runner.stop()


def test_sync_store_device_lookup_is_thread_safe(tmp_path):
    """`device_for` writes `last_seen` on EVERY authenticated request.

    It is the most frequently racing write in the engine: two overlapping
    requests from one phone were enough to collide two commits.
    """
    sync = SyncStore(tmp_path / "sync.db", tmp_path / "packages")
    try:
        tokens = [sync.pair(f"Phone {i}") for i in range(4)]
        errors: list[BaseException] = []
        start = threading.Barrier(len(tokens))

        def hammer(token: str) -> None:
            try:
                start.wait(timeout=10)
                for _ in range(150):
                    assert sync.device_for(token) is not None
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        threads = [
            threading.Thread(target=hammer, args=(t,), daemon=True) for t in tokens
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert not errors, f"concurrent auth lookups raised: {errors[0]!r}"
    finally:
        sync.close()


def test_a_queued_job_survives_the_engine_restarting_elsewhere(store, tmp_path, monkeypatch):
    """Source paths are stored absolute.

    The queue outlives the process that filled it, and a relative path is
    resolved against whatever directory the next process happens to be in.
    A job added while the engine ran from one directory failed to ingest
    after a restart from another, reporting FileNotFoundError for a book
    that had not moved.
    """
    originals = tmp_path / "originals"
    originals.mkdir()
    book = originals / "A Book.epub"
    book.write_bytes(b"not really an epub")

    monkeypatch.chdir(tmp_path)
    job = store.add(Path("originals/A Book.epub"), "A Book", "bm_daniel")

    assert Path(job.source_path).is_absolute()
    # Still found from a completely different working directory.
    monkeypatch.chdir(tmp_path.parent)
    assert Path(store.get(job.id).source_path).is_file()


# ---- what stage 5 reports about loudness ---------------------------------


def test_voice_detail_says_nothing_about_loudness_when_nothing_was_measured():
    """Normalisation off, or ffmpeg unable to measure: the old wording stands
    rather than a misleading '0.0 dB'."""
    from book_narrator_engine.jobs.pipeline import _voice_detail

    assert _voice_detail(23, [], []) == "23 chapters recorded"


def test_voice_detail_reports_the_median_gain():
    from book_narrator_engine.jobs.pipeline import _voice_detail
    from book_narrator_engine.loudness import TARGET_LUFS

    detail = _voice_detail(3, [4.0, 5.0, 6.0], [])
    assert "3 chapters recorded" in detail
    assert f"{TARGET_LUFS:.0f} LUFS" in detail
    assert "+5.0 dB" in detail, detail
    assert "peak limited" not in detail


def test_voice_detail_counts_peak_limited_chapters():
    """A book where most chapters are peak limited has a problem upstream in
    the voice clip, and that has to be visible without reading the log."""
    from book_narrator_engine.jobs.pipeline import _voice_detail

    detail = _voice_detail(4, [2.0, 2.0, 2.0, 2.0], ["ch_002", "ch_003"])
    assert "2 of 4 peak limited" in detail, detail


# ---- resuming stage 5 without shipping the wrong audio -------------------


def _recorded_chapter(audio: Path, chapter_id: str, *, size: int = 2048,
                      timings: bool = True) -> Path:
    opus = audio / f"{chapter_id}.opus"
    opus.parent.mkdir(parents=True, exist_ok=True)
    opus.write_bytes(b"\0" * size)
    if timings:
        (audio / f"{chapter_id}.timings.json").write_text("[]", encoding="utf-8")
    return opus


def test_a_chapter_recorded_in_the_same_voice_is_reused(tmp_path):
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    opus = _recorded_chapter(audio, "ch_001")
    ledger = _RecordedLedger(audio)
    ledger.record("ch_001", "pk:karen_savage", opus)

    assert _RecordedLedger(audio).is_usable("ch_001", "pk:karen_savage")


def test_a_chapter_recorded_in_another_voice_is_re_recorded(tmp_path):
    """The silent one. Re-queuing a book with a different voice used to skip
    every chapter the OLD voice had finished, producing an audiobook read by
    two narrators with nothing to say so."""
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    opus = _recorded_chapter(audio, "ch_001")
    ledger = _RecordedLedger(audio)
    ledger.record("ch_001", "bm_daniel", opus)

    assert not _RecordedLedger(audio).is_usable("ch_001", "pk:karen_savage")


def test_a_zero_byte_chapter_is_never_reused(tmp_path):
    """Found in a real run: three 0-byte .opus files left by a run that died
    mid-encode were counted as finished and about to be packaged."""
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    opus = _recorded_chapter(audio, "ch_001", size=0)
    ledger = _RecordedLedger(audio)
    ledger.record("ch_001", "pk:karen_savage", opus)

    assert not _RecordedLedger(audio).is_usable("ch_001", "pk:karen_savage")


def test_a_chapter_without_timings_is_re_recorded(tmp_path):
    """Audio with no timings cannot be highlighted, which is the whole point
    of the package."""
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    opus = _recorded_chapter(audio, "ch_001", timings=False)
    ledger = _RecordedLedger(audio)
    ledger.record("ch_001", "pk:karen_savage", opus)

    assert not _RecordedLedger(audio).is_usable("ch_001", "pk:karen_savage")


def test_audio_from_before_the_ledger_existed_is_re_recorded(tmp_path):
    """No entry means an unknown voice. Re-recording is the safe direction."""
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    _recorded_chapter(audio, "ch_012")
    assert not _RecordedLedger(audio).is_usable("ch_012", "pk:karen_savage")


def test_a_damaged_ledger_re_records_rather_than_guessing(tmp_path):
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    _recorded_chapter(audio, "ch_001")
    (audio / _RecordedLedger.NAME).write_text("{not json", encoding="utf-8")
    assert not _RecordedLedger(audio).is_usable("ch_001", "pk:karen_savage")


def test_the_ledger_survives_being_killed_between_chapters(tmp_path):
    """Written after every chapter rather than once at the end."""
    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    ledger = _RecordedLedger(audio)
    for cid in ("ch_001", "ch_002", "ch_003"):
        ledger.record(cid, "pk:karen_savage", _recorded_chapter(audio, cid))
        # Re-read from disk each time, as a fresh process would.
        fresh = _RecordedLedger(audio)
        assert fresh.is_usable(cid, "pk:karen_savage"), cid


def test_a_chapter_mastered_under_an_older_rule_is_re_recorded(tmp_path):
    """Same class of bug as the voice one: mixing chapters levelled two ways
    makes a book that steps in volume."""
    import json as _json

    from book_narrator_engine.jobs.pipeline import _RecordedLedger

    audio = tmp_path / "audio"
    _recorded_chapter(audio, "ch_001")
    (audio / _RecordedLedger.NAME).write_text(
        _json.dumps({"chapters": {"ch_001": {"voice": "pk:karen_savage", "bytes": 2048}}}),
        encoding="utf-8",
    )
    assert not _RecordedLedger(audio).is_usable("ch_001", "pk:karen_savage")


def test_voice_detail_reports_how_hard_the_limiter_worked():
    from book_narrator_engine.jobs.pipeline import _voice_detail

    detail = _voice_detail(3, [2.0, 3.0, 4.0], ["ch_001", "ch_003"], [2.5, 3.8])
    assert "2 of 3 peak limited" in detail
    assert "limiter up to 3.8 dB" in detail, detail


def test_voice_detail_reports_the_spread_of_the_finished_chapters():
    """The property a listener notices, measured on what was encoded."""
    from book_narrator_engine.jobs.pipeline import _voice_detail

    detail = _voice_detail(3, [2.0, 3.0, 4.0], [], None, [-23.1, -22.9, -23.0])
    assert "spread 0.2 LU" in detail, detail
