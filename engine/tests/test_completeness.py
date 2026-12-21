"""A sentence that stops early, and an engine that runs out of memory.

Both came out of recording one real book (CONTEXT §34), and both looked like
success from outside: there was audio, or there was a finished chapter.
"""
import numpy as np
import pytest

from book_narrator_engine.engines import completeness as C

RATE = 24_000
LINE = (
    "The sentence quoted above hardly strikes me as one that could have been "
    "written in the full flush of victory."
)


def _seconds(s):
    return np.ones(int(s * RATE), dtype=np.float32)


def test_the_real_truncation_is_caught_and_real_narration_is_not():
    assert C.is_truncated("x" * 123, _seconds(1.8), RATE)      # 67 chars/s
    assert not C.is_truncated("x" * 123, _seconds(123 / 24.4), RATE)  # fastest real


def test_short_lines_are_never_judged_by_pace():
    assert not C.is_truncated("No.", _seconds(0.05), RATE)


def test_a_cut_off_sentence_is_asked_for_again():
    answers = [_seconds(1.0), _seconds(5.0)]
    got = C.say_all(lambda _t: answers.pop(0), LINE, lambda: RATE)
    assert got.size == 5 * RATE
    assert answers == []


def test_a_sentence_that_keeps_stopping_is_said_in_two_parts():
    asked = []

    def say(text):
        asked.append(text)
        return _seconds(0.5) if text == LINE else _seconds(len(text) / 18)

    got = C.say_all(say, LINE, lambda: RATE)
    assert not C.is_truncated(LINE, got, RATE)
    assert "".join(asked[-2:]).replace(" ", "") == LINE.replace(" ", "")


def test_it_gives_up_with_the_best_it_heard_rather_than_looping():
    calls = []

    def say(text):
        calls.append(text)
        return _seconds(0.2)

    assert C.say_all(say, LINE, lambda: RATE).size > 0
    assert len(calls) < 30


def test_halves_lose_no_words():
    for text in (LINE, "word " * 30, "a, b; c. " * 12, "[Tu Mu says: yes.] And so on it went."):
        left, right = C.halves(text.strip())
        assert (left + " " + right).split() == text.split()


@pytest.mark.parametrize("error", [
    "RuntimeError: DefaultCPUAllocator: not enough memory: you tried to allocate 2678784 bytes.",
    "OSError: [WinError 1455] The paging file is too small",
])
@pytest.mark.parametrize("name", ["pocket", "nano"])
def test_out_of_memory_stops_the_chapter_instead_of_dropping_the_line(name, error, monkeypatch):
    import importlib
    import io
    import json

    mod = importlib.import_module(f"book_narrator_engine.engines.{name}")
    cls = getattr(mod, f"{name.title()}Engine")
    failure = getattr(mod, f"{name.title()}Unavailable")

    class Proc:
        stdin = io.BytesIO()
        stdout = io.BytesIO(json.dumps({"ok": False, "error": error}).encode() + b"\n")

        def poll(self):
            return 0

    engine = cls()
    monkeypatch.setattr(engine, "_start", lambda: Proc())
    with pytest.raises(failure):
        engine.synth(LINE, "pk_alba")


def test_a_book_is_credited_to_the_engine_that_read_it(tmp_path):
    from book_narrator_engine.engines.tts import engine_name

    assert engine_name("bm_daniel")[0] == "kokoro"
    assert engine_name("pk_alba")[0] == "pocket"
    assert engine_name("pk:karen_savage", voices_dir=tmp_path)[0] == "pocket"
    assert engine_name("cb:karen_savage", voices_dir=tmp_path)[0] == "nano"
    assert engine_name("cb_default")[0] == "nano"
