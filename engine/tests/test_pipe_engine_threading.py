"""Pipe-backed engines under Stage 5's thread pool. Phase 6.

Stage 5 synthesises each batch through a `ThreadPoolExecutor`, which is right
for Kokoro — in-process, and ONNX Runtime releases the GIL — and was wrong for
every engine that lives behind a pipe.

A real run of Art of War loaded Pocket TTS **24 times** and then failed for
want of memory. `_start` was a check-then-act race: each of the six worker
threads saw `_proc is None` and spawned its own 1.5 GB subprocess. The
memory was the symptom people notice; the quieter half is that the protocol
is one request and one audio block at a time, so two threads sharing that
pipe read each other's replies and chapter 3's audio comes back as chapter
7's.

These tests drive the engines with no model behind them: a fake subprocess
counts spawns and answers the protocol, so the concurrency is real and the
gigabytes are not.
"""
import threading
import time

import numpy as np
import pytest

from book_narrator_engine.engines.nano import NanoEngine
from book_narrator_engine.engines.pocket import PocketEngine

ENGINES = [PocketEngine, NanoEngine]


class FakePipe:
    """Answers the worker protocol, and notices if two callers interleave."""

    SAMPLES = 480

    def __init__(self, tracker):
        self._tracker = tracker
        self._pending = bytearray()
        self.stdin = self
        self.stdout = self
        # An "exchange" runs from the request being written until the last
        # byte of its audio has been read. Anyone else touching the pipe in
        # that window is the interleaving the lock exists to prevent, and
        # whose consequence is reading somebody else's audio.
        self._owner: int | None = None

    def _touch(self, opening: bool = False) -> None:
        me = threading.get_ident()
        if opening:
            if self._owner is not None and self._owner != me:
                self._tracker.interleaved = True
            self._owner = me
        elif self._owner is not None and self._owner != me:
            self._tracker.interleaved = True

    # -- stdin --
    def write(self, data: bytes):
        self._touch(opening=True)
        # Latency on the REQUEST side, which is where the window really is:
        # the engine writes, then waits for a reply.
        time.sleep(0.004)
        if b'"op": "synth"' in data or b'"op":"synth"' in data:
            raw = np.full(self.SAMPLES, 0.25, dtype=np.float32).tobytes()
            self._pending += b'{"ok": true, "rate": 24000, "bytes": %d}\n' % len(raw)
            self._pending += raw
        else:
            self._pending += b'{"ok": true, "rate": 24000}\n'
            self._owner = None  # nothing further to read

    def flush(self):
        pass

    # -- stdout --
    def readline(self) -> bytes:
        self._touch()
        time.sleep(0.004)
        index = self._pending.find(b"\n")
        if index < 0:
            return b""
        line = bytes(self._pending[: index + 1])
        del self._pending[: index + 1]
        return line

    def read(self, count: int) -> bytes:
        self._touch()
        time.sleep(0.002)
        block = bytes(self._pending[:count])
        del self._pending[:count]
        if not self._pending:
            self._owner = None  # exchange complete
        return block

    def poll(self):
        return None

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


class Tracker:
    def __init__(self):
        self.spawns = 0
        self.interleaved = False
        self._guard = threading.Lock()

    def spawn(self, *args, **kwargs):
        with self._guard:
            self.spawns += 1
        # Model loads are slow, which is what widened the race window.
        time.sleep(0.05)
        return FakePipe(self)


@pytest.fixture()
def tracked(monkeypatch):
    tracker = Tracker()
    monkeypatch.setattr(
        "subprocess.Popen", lambda *a, **k: tracker.spawn(*a, **k)
    )
    return tracker


def _pretend_installed(monkeypatch, engine):
    """The engines refuse to spawn when the interpreter is missing, and check
    free memory first. Neither is what these tests are about."""
    engine._python = _AlwaysFile()
    monkeypatch.setattr(
        "book_narrator_engine.engines.memory.shortfall", lambda name: None
    )


class _AlwaysFile:
    def is_file(self):
        return True

    def __str__(self):
        return "fake-python"


@pytest.mark.parametrize("cls", ENGINES)
def test_twelve_threads_spawn_exactly_one_worker(cls, tracked, monkeypatch):
    """The bug, directly: six threads used to mean six models in memory."""
    engine = cls()
    _pretend_installed(monkeypatch, engine)

    def say(i):
        return engine.synth(f"Sentence number {i}.", "cb_default")

    threads = [threading.Thread(target=say, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert tracked.spawns == 1, (
        f"{cls.__name__} spawned {tracked.spawns} workers for 12 threads; "
        f"each one loads the whole model"
    )


@pytest.mark.parametrize("cls", ENGINES)
def test_requests_never_interleave_on_the_pipe(cls, tracked, monkeypatch):
    """The quieter half. One JSON line and one audio block at a time, or a
    thread reads somebody else's reply.

    The worker is started FIRST, deliberately. With `_proc` already set every
    thread reuses the one pipe, which is the state in which interleaving is
    possible at all — if each thread spawns its own worker instead, they
    cannot tread on each other and this test would prove nothing.
    """
    engine = cls()
    _pretend_installed(monkeypatch, engine)
    engine.synth("Warm up.", "cb_default")
    assert tracked.spawns == 1

    threads = [
        threading.Thread(target=lambda i=i: engine.synth(f"Line {i}.", "cb_default"))
        for i in range(10)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not tracked.interleaved, (
        f"{cls.__name__} let two threads use the pipe at once"
    )


@pytest.mark.parametrize("cls", ENGINES)
def test_every_thread_gets_its_audio_back(cls, tracked, monkeypatch):
    engine = cls()
    _pretend_installed(monkeypatch, engine)

    results: list[np.ndarray] = []
    guard = threading.Lock()

    def say(i):
        got = engine.synth(f"Line {i}.", "cb_default")
        with guard:
            results.append(got)

    threads = [threading.Thread(target=say, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert len(results) == 8
    for got in results:
        assert got.size == 480, f"got {got.size} samples instead of 480"
        assert got.dtype == np.float32


@pytest.mark.parametrize("cls", ENGINES)
def test_closing_while_threads_are_working_does_not_deadlock(cls, tracked, monkeypatch):
    """`close` takes the same lock, so it must not wedge against `synth`."""
    engine = cls()
    _pretend_installed(monkeypatch, engine)

    stop = threading.Event()

    def busy():
        while not stop.is_set():
            engine.synth("A line.", "cb_default")

    worker = threading.Thread(target=busy, daemon=True)
    worker.start()
    time.sleep(0.1)
    engine.close()          # must return promptly
    stop.set()
    worker.join(timeout=10)
    assert not worker.is_alive(), "close() left a synth thread wedged"
