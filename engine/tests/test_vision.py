"""Stage 4's describer.

The model itself is not exercised here — it is a 1.9 GB download that takes
half a minute per figure on this CPU. What is pinned is everything around
it: the prompt that makes a description be *about the book's point*, and the
cleaning that stands between a chatty language model and a text-to-speech
engine that will pronounce whatever it is handed.

Every case in `clean` came out of a real reply.
"""

from __future__ import annotations

import io
import json

import pytest

from book_narrator_engine.engines.vision import (
    DescribeError,
    OllamaVision,
    build_prompt,
    clean,
)

# ---- the prompt ----------------------------------------------------------


def test_the_prompt_carries_the_caption_and_the_surrounding_text():
    """README §4: this is what makes it about the book's point."""
    p = build_prompt("Figure 3.2: the parse tree", "As shown in Figure 3.2, ...")
    assert "Figure 3.2: the parse tree" in p
    assert "As shown in Figure 3.2" in p


def test_the_prompt_omits_what_the_book_did_not_give():
    p = build_prompt(None, None)
    assert "caption" not in p.lower().split("no markdown")[0]
    assert "None" not in p
    # The instruction itself always survives.
    assert "2 to 4" in p


def test_the_prompt_forbids_the_filler_and_the_markdown():
    p = build_prompt(None, None).lower()
    assert "no markdown" in p
    assert "this image shows" in p


# ---- cleaning ------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("This image shows a parse tree.", "A parse tree."),
        ("The figure depicts: a flow of data.", "A flow of data."),
        ("In this diagram, boxes feed arrows.", "Boxes feed arrows."),
        # Markdown a text-to-speech engine would read out character by
        # character, or stumble over.
        ("**Bold** and `code` and *italic* here.", "Bold and code and italic here."),
        ("## Heading\nDescription: the real text.", "Heading the real text."),
        ("Description: a flow of data.", "A flow of data."),
        ("- First point\n- Second point", "First point Second point."),
        ("1. First item\n2. Second item", "First item Second item."),
        # Reasoning leaking through despite think=false.
        ("<think>Hmm.</think> The actual answer.", "The actual answer."),
        ("", ""),
        ("   \n  ", ""),
    ],
)
def test_clean(raw, expected):
    assert clean(raw) == expected


def test_arithmetic_is_not_mistaken_for_a_bullet():
    """The bullet rule requires a space after the marker, for this reason."""
    assert clean("Front ends feed back ends. 2 * 3 is six.") == (
        "Front ends feed back ends. 2 * 3 is six."
    )


def test_more_than_four_sentences_are_trimmed():
    five = "One. Two. Three. Four. Five."
    assert clean(five) == "One. Two. Three. Four."
    assert clean(five, max_sentences=2) == "One. Two."


def test_a_reply_cut_off_by_the_output_cap_keeps_only_whole_sentences():
    """`num_predict` stops the model mid-word; that must not be spoken."""
    assert clean("A full sentence. Another full one. And then it tru") == (
        "A full sentence. Another full one."
    )


def test_a_single_unfinished_sentence_is_kept_rather_than_dropped():
    """Better a slightly short description than a figure read out silently."""
    assert clean("A tree of expression nodes") == "A tree of expression nodes."


# ---- talking to Ollama ---------------------------------------------------


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _reply(text: str) -> _FakeResponse:
    return _FakeResponse(json.dumps({"response": text}).encode())


def test_describe_sends_the_image_and_returns_cleaned_text(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data)
        return _reply("This image shows a parse tree of an expression.")

    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen", fake_urlopen
    )

    out = OllamaVision().describe(
        b"\x89PNG fake", caption="Figure 1", context="the text around it"
    )

    assert out == "A parse tree of an expression."
    assert seen["url"].endswith("/api/generate")
    assert seen["body"]["images"], "the image must actually be sent"
    assert seen["body"]["stream"] is False
    # The two settings that make this usable at all, per the benchmark in
    # the module docstring: bounded generation, and no reasoning preamble.
    assert "num_predict" not in seen["body"]["options"], (
        "uncapped by default: a cap does not bound the cost, it only decides "
        "whether the time is wasted - see the module docstring"
    )
    assert seen["body"]["think"] is False


def test_an_empty_reply_is_an_error_not_an_empty_description(monkeypatch):
    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen",
        lambda *a, **k: _reply("   "),
    )
    with pytest.raises(DescribeError):
        OllamaVision().describe(b"x", caption=None, context=None)


def test_an_unreachable_ollama_says_where_it_looked(monkeypatch):
    def boom(*a, **k):
        raise OSError("connection refused")

    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen", boom
    )
    with pytest.raises(DescribeError) as caught:
        OllamaVision(host="http://127.0.0.1:9999").describe(
            b"x", caption=None, context=None
        )
    assert "127.0.0.1:9999" in str(caught.value)


def test_available_is_false_when_ollama_is_down(monkeypatch):
    def boom(*a, **k):
        raise OSError("nope")

    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen", boom
    )
    assert OllamaVision().available() is False


def test_available_is_true_when_the_model_is_pulled(monkeypatch):
    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen",
        lambda *a, **k: _FakeResponse(
            json.dumps({"models": [{"name": "qwen3-vl:2b"}]}).encode()
        ),
    )
    assert OllamaVision(model="qwen3-vl:2b").available() is True


def test_available_is_false_when_a_different_model_is_pulled(monkeypatch):
    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen",
        lambda *a, **k: _FakeResponse(
            json.dumps({"models": [{"name": "llama3:8b"}]}).encode()
        ),
    )
    assert OllamaVision(model="qwen3-vl:2b").available() is False


def test_the_context_window_is_left_to_ollama(monkeypatch):
    """Raising it was tried, and made things worse.

    At the default 4096 a failing figure stopped for length after eleven
    minutes: prompt 1099 + generated 2997 = 4096 exactly, ten thousand
    characters of reasoning, empty answer. Raised to 8192, the same two
    figures ran for THIRTY MINUTES each and still did not finish - the room
    went into more deliberation, not into an answer.

    So no window is sent. The wall was the only thing ending the spiral.
    """
    seen = {}

    def fake_urlopen(request, timeout=None):
        seen.update(json.loads(request.data))
        return _reply("A description.")

    monkeypatch.setattr(
        "book_narrator_engine.engines.vision.urllib.request.urlopen", fake_urlopen
    )
    OllamaVision().describe(b"x", caption=None, context=None)
    assert "num_ctx" not in seen["options"]
