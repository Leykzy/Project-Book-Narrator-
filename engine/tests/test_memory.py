"""Asking whether there is room, and saying so when there is not. Phase 6.

Every message here replaced one that a real run actually produced. The point
of the module is not the arithmetic - it is that the arithmetic gets turned
into a sentence worth reading, so these tests mostly check the sentence.
"""
import pytest

from book_narrator_engine.engines import memory as M


# ---- recognising the failure ---------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        # The one that actually killed a book at stage 5.
        "load failed: [enforce fail at alloc_cpu.cpp:117] data. "
        "DefaultCPUAllocator: not enough memory: you tried to allocate 16777216 bytes.",
        "RuntimeError: [enforce fail at alloc_cpu.cpp:117]",
        "OSError: [Errno 12] Cannot allocate memory",
        "std::bad_alloc",
        "MemoryError",
        "CUDA out of memory",
    ],
)
def test_memory_failures_are_recognised(message):
    assert M.looks_like_oom(message)


@pytest.mark.parametrize(
    "message",
    [
        "ModuleNotFoundError: No module named 'yaml'",
        "FileNotFoundError: voices/mine.wav",
        "could not use voice 'alba'",
        "",
    ],
)
def test_unrelated_failures_are_not_mistaken_for_memory(message):
    assert not M.looks_like_oom(message)
    assert not M.looks_like_commit_limit(message)


def test_the_windows_commit_limit_is_told_apart_from_being_out_of_ram():
    """Different cause, different fix. Closing a browser does not raise the
    commit limit, and enlarging the page file does not free RAM."""
    message = (
        "load failed: The paging file is too small for this operation to "
        "complete. (os error 1455)"
    )
    assert M.looks_like_commit_limit(message)


# ---- the message ---------------------------------------------------------


def test_an_unrelated_failure_passes_through_word_for_word():
    """Only memory failures get rewritten. Anything else must survive
    untouched, or a real error is replaced by a guess about memory."""
    original = "ModuleNotFoundError: No module named 'pocket_tts'"
    assert M.explain("pocket", original) == original


def test_the_oom_message_does_not_quote_the_meaningless_byte_count():
    """16777216 is the allocation that happened to fail, not the gigabyte
    that was missing. Repeating it sends someone chasing 16 MB."""
    said = M.explain(
        "pocket",
        "DefaultCPUAllocator: not enough memory: you tried to allocate 16777216 bytes.",
    )
    assert "16777216" not in said
    assert "memory" in said.lower()
    # It must say what to do, not merely what happened.
    assert "again" in said.lower() or "close" in said.lower()


def test_the_commit_limit_message_explains_it_is_not_free_ram():
    said = M.explain("pocket", "The paging file is too small. (os error 1455)")
    assert "page file" in said.lower()
    assert "commit" in said.lower()
    # And points at the setting that actually fixes it.
    assert "virtual memory" in said.lower()


def test_the_commit_limit_message_is_used_even_though_it_mentions_memory():
    """`looks_like_oom` would also match some of these strings. The commit
    branch has to win, or the advice is wrong."""
    said = M.explain(
        "nano",
        "not enough memory: The paging file is too small for this "
        "operation to complete. (os error 1455)",
    )
    assert "page file" in said.lower()


# ---- the pre-flight check ------------------------------------------------


def test_nano_is_known_to_need_more_than_pocket():
    """From the measurements in CONTEXT §30. If these ever invert, something
    has been edited without re-measuring."""
    assert M.PEAK_RSS_MB["nano"] > M.PEAK_RSS_MB["pocket"]
    assert M.PEAK_RSS_MB["pocket"] > 1000


def test_an_unknown_engine_is_never_blocked(monkeypatch):
    """Kokoro has no entry and must not be refused for want of one."""
    monkeypatch.setattr(M, "available_mb", lambda: 1.0)
    assert M.shortfall("kokoro") is None


def test_plenty_of_memory_means_no_complaint(monkeypatch):
    monkeypatch.setattr(M, "available_mb", lambda: 12_000.0)
    assert M.shortfall("pocket") is None
    assert M.shortfall("nano") is None


def test_too_little_memory_names_the_engine_the_need_and_the_hogs(monkeypatch):
    monkeypatch.setattr(M, "available_mb", lambda: 300.0)
    monkeypatch.setattr(M, "hogs", lambda limit=4: [("brave.exe", 4096.0)])
    said = M.shortfall("pocket")
    assert said is not None
    assert "pocket" in said
    assert "brave.exe" in said
    assert "4.0 GB" in said


def test_headroom_is_required_not_just_the_bare_peak(monkeypatch):
    """A machine sitting exactly on the measured peak thrashes rather than
    failing outright, which is harder to diagnose, so some slack is demanded."""
    monkeypatch.setattr(M, "available_mb", lambda: M.PEAK_RSS_MB["pocket"] + 1)
    assert M.shortfall("pocket") is not None


def test_unmeasurable_memory_never_blocks_a_run(monkeypatch):
    """Without psutil the engine must behave exactly as it did before this
    module existed. A check that cannot run must not become a refusal."""
    monkeypatch.setattr(M, "available_mb", lambda: None)
    assert M.shortfall("pocket") is None
    assert M.shortfall("nano") is None


def test_memcompression_is_not_blamed(monkeypatch):
    """Windows compresses pages BECAUSE memory is short. Listing it as a
    cause sends someone chasing a symptom."""
    import psutil

    class FakeProc:
        def __init__(self, name, rss):
            self.info = {"name": name, "memory_info": type("M", (), {"rss": rss})()}

    monkeypatch.setattr(
        psutil,
        "process_iter",
        lambda attrs=None: [
            FakeProc("MemCompression", 3 * 1024**3),
            FakeProc("brave.exe", 2 * 1024**3),
        ],
    )
    names = [name for name, _ in M.hogs()]
    assert "MemCompression" not in names
    assert "brave.exe" in names


def test_hogs_aggregates_a_browsers_many_processes(monkeypatch):
    """Thirty renderer rows hide the answer; one row gives it."""
    import psutil

    class FakeProc:
        def __init__(self, name, rss):
            self.info = {"name": name, "memory_info": type("M", (), {"rss": rss})()}

    monkeypatch.setattr(
        psutil,
        "process_iter",
        lambda attrs=None: [FakeProc("brave.exe", 500 * 1024**2) for _ in range(8)],
    )
    ranked = M.hogs()
    assert len(ranked) == 1
    assert ranked[0][0] == "brave.exe"
    assert ranked[0][1] == pytest.approx(4000, abs=50)
