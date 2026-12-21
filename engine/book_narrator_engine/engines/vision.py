"""Stage 4's describer: Qwen3-VL through Ollama. README §4.

> **Prompt** = the image + its caption + the paragraph that references it
> ("as shown in Figure 3.2…"). This is what makes the description *about the
> book's point*, not just "a diagram with boxes".

**On speed.** README §12 left "Qwen3-VL 2B vs 4B on the i7-1265U" to be
benchmarked here. Measured on one real textbook diagram, 2B on CPU:

    777px image, no output cap:  188.1s   prompt eval 1.0s   generation 186.7s

The image costs nothing — one second to read 1141 tokens including the
picture. All of it is generation, because asked for "2 to 4 sentences" the
model produced **932 tokens** at about five a second and kept going.

So the picture size is irrelevant and the token budget is everything, which
is the opposite of what it looks like before measuring.

**Why the budget cannot simply be cut.** Qwen3 is a reasoning model, and on
Ollama 0.40.16 it reasons whatever it is told. Capping generation at 140
tokens produced `done_reason: "length"`, an EMPTY `response`, and 477
tokens of deliberation in a separate `thinking` field — a figure that cost
twenty seconds and said nothing. None of these turned it off:

* `"think": false` on `/api/generate`
* `"think": false` on `/api/chat`
* `/no_think` appended to the prompt, the Qwen convention
* a JSON schema in `format`, which usually forces immediate emission

So the budget has to cover the thinking as well as the answer, and a figure
costs a couple of minutes on this CPU. That is the honest price of this
model here; a non-reasoning vision model would be several times faster, and
is the first thing to try if Stage 4 ever needs to be quick.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request
from typing import Protocol

#: Ollama's default address. The engine never reaches off this machine.
DEFAULT_HOST = "http://127.0.0.1:11434"

#: Chosen by measurement, not by the README's first guess. Five real
#: textbook figures, same prompt, same machine, CPU only:
#:
#:   model                  usable   seconds/figure      RAM
#:   qwen2.5vl:3b            5 / 5   125-152 (sd 10)    2.8 GB
#:   granite3.2-vision:2b    4 / 5   171-401 + a timeout 3.1 GB
#:   qwen3-vl:2b             3 / 5   177-653            2.0 GB
#:
#: qwen3-vl reasons and cannot be stopped from it (see below), which is both
#: the slowness and the failures. Granite is sold for charts and diagrams and
#: is genuinely literal about them — "two boxes connected by an arrow" — but
#: it describes the geometry rather than the point, misread an abstract
#: syntax tree outright, is SLOWER and uses MORE memory than qwen2.5vl
#: despite being the smaller download.
DEFAULT_MODEL = "qwen2.5vl:3b"

#: No cap by default, and that is a measured decision rather than laziness.
#:
#: Qwen3's reasoning expands to fill whatever budget it is given. Capping at
#: 140 tokens returned an empty answer after 21s; raising it to 1100 returned
#: an empty answer after 240s, still mid-thought, having burnt four minutes
#: to say nothing. A cap does not bound the cost, it only decides whether the
#: time is wasted. Uncapped, the model finishes thinking and answers in
#: roughly three minutes.
#:
#: Set it to a number for a model that does not reason, where it is once
#: again the most valuable setting here.
NUM_PREDICT: int | None = None

#: Keep the model resident between figures. Loading 1.9 GB back in for every
#: figure in a book would cost more than describing it.
KEEP_ALIVE = "10m"

#: Left to Ollama's default, and that IS the measured answer rather than a
#: shrug. Raising it was tried and made things worse.
#:
#: Describing five real textbook figures produced three descriptions and two
#: empty answers. One failure, measured at the default 4096:
#:
#:     prompt_eval 1099 + eval 2997 = 4096 exactly
#:     done_reason "length", thinking 10,021 characters, response ""
#:
#: The picture is not the problem — barely a thousand tokens of that. The
#: model produced three thousand tokens of reasoning and ran out of window
#: before writing a word of answer. It had described that same image
#: successfully on its own earlier, in 177s.
#:
#: So the window was raised to 8192 to give the answer room. Both figures
#: then ran for THIRTY MINUTES each and still did not finish: the extra room
#: went into more deliberation, not into an answer. The 4096 wall was not
#: the bug, it was the only thing ending the spiral — and failing in eleven
#: minutes beats failing in thirty.
#:
#: The window is therefore not the lever. Unbounded reasoning is, and the
#: only real fix is a model that does not do it — see the module docstring.
#: Kept as a parameter so a different model can be tuned; None means "do not
#: send one and let Ollama decide".
NUM_CTX: int | None = None

#: Generous, and measured rather than guessed. 600s looked ample against a
#: three-minute figure until a run timed out at exactly 600s while something
#: else was using the cores — and on a machine that also runs Kokoro, hours
#: of synthesis and a Flutter build, that is normal rather than unlucky. The
#: cost of waiting is waiting; the cost of being too strict is a figure
#: thrown away after ten minutes of work.
TIMEOUT_SECONDS = 1800


class DescribeError(RuntimeError):
    """The model could not be reached, or gave nothing usable."""


class FigureDescriber(Protocol):
    """What Stage 4 needs. A stub implements this in the tests."""

    @property
    def model_name(self) -> str: ...

    def describe(
        self, image: bytes, *, caption: str | None, context: str | None
    ) -> str: ...


def build_prompt(caption: str | None, context: str | None) -> str:
    """The prompt from README §4, with whatever context the book gave us.

    The caption and the referencing text are what turn "a diagram with boxes
    and arrows" into a description of the point the book is making, so they
    go in when they exist and are simply left out when they do not.
    """
    parts = [
        "This figure comes from a book. It will be read aloud to someone "
        "who cannot see it.",
    ]
    if caption:
        parts.append(f'Its printed caption is: "{caption.strip()}"')
    if context:
        parts.append(f'The text around it says: "{context.strip()}"')

    parts.append(
        "Describe the figure in 2 to 4 short sentences of plain spoken "
        "English. Say what it shows and how it relates to what the book is "
        "saying. Write only the description itself: no markdown, no bullet "
        'points, no headings, and do not begin with "this image shows", '
        '"the figure depicts" or similar.'
    )
    return "\n\n".join(parts)


#: Openers that waste the listener's time. The prompt asks the model not to
#: use them; this is for when it does anyway.
_FILLER = re.compile(
    r"^\s*(?:(?:in\s+)?this\s+(?:image|figure|diagram|picture|illustration)"
    r"|the\s+(?:image|figure|diagram|picture|illustration))\s*"
    r"(?:shows|depicts|illustrates|presents|displays|is|appears\s+to\s+be)?"
    r"[\s,:-]*",
    re.IGNORECASE,
)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def clean(text: str, *, max_sentences: int = 4) -> str:
    """Make the model's answer safe to hand to a text-to-speech engine.

    Everything here has been seen in a real reply: markdown emphasis and
    backticks around identifiers, a bulleted list, a "Description:" label,
    and the filler opener the prompt explicitly forbids. None of it is
    pronounceable, so none of it reaches Kokoro.
    """
    out = (text or "").strip()
    if not out:
        return ""

    # Reasoning models sometimes emit a think block even when asked not to.
    out = re.sub(r"<think>.*?</think>", " ", out, flags=re.DOTALL | re.IGNORECASE)

    # Emphasis and code ticks first. Bullet stripping must come after, or a
    # line beginning "**Bold**" loses its opening stars to the bullet rule
    # and the emphasis rule then eats the wrong half of the line.
    out = out.replace("`", "")
    out = re.sub(r"\*{1,3}([^*\n]+)\*{1,3}", r"\1", out)
    out = re.sub(r"__([^_\n]+)__", r"\1", out)

    # A bullet is a marker FOLLOWED BY SPACE. Requiring the space is what
    # stops this rule from mangling emphasis and arithmetic.
    out = re.sub(r"^[ \t>]*(?:[-*•]|\d+[.)])[ \t]+", "", out, flags=re.MULTILINE)
    out = re.sub(r"^[ \t]*#{1,6}[ \t]*", "", out, flags=re.MULTILINE)
    # Per line as well as after the collapse below, because a label is often
    # on its own line beneath a heading, where neither anchor alone sees it.
    out = re.sub(
        r"^[ \t]*(?:description|answer|caption)[ \t]*[:\-][ \t]*",
        "",
        out,
        flags=re.IGNORECASE | re.MULTILINE,
    )

    out = re.sub(r"\s+", " ", out).strip()

    # After the collapse, not before: these labels are often on their own
    # line under a heading, so anchoring to the start of the original text
    # misses them entirely.
    out = re.sub(r"^(?:description|answer|caption)\s*[:\-]\s*", "", out, flags=re.I)
    out = _FILLER.sub("", out, count=1).strip()
    if not out:
        return ""
    out = out[0].upper() + out[1:]

    sentences = [s.strip() for s in _SENTENCE_END.split(out) if s.strip()]
    whole = [s for s in sentences if s.endswith((".", "!", "?"))]

    # A hard output cap can stop the model mid-sentence, so prefer the
    # sentences that finished. If none did, the text is still better than
    # silence — a figure with no description is simply not read out at all.
    chosen = (whole or sentences)[:max_sentences]
    out = " ".join(chosen).strip()
    if out and out[-1] not in ".!?":
        out += "."
    return out


class OllamaVision:
    """Qwen3-VL over Ollama's HTTP API."""

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        host: str = DEFAULT_HOST,
        *,
        num_predict: int | None = NUM_PREDICT,
        num_ctx: int | None = NUM_CTX,
        max_sentences: int = 4,
        timeout: int = TIMEOUT_SECONDS,
    ) -> None:
        self._model = model
        self._host = host.rstrip("/")
        self._num_predict = num_predict
        self._num_ctx = num_ctx
        self._max_sentences = max_sentences
        self._timeout = timeout

    @property
    def model_name(self) -> str:
        return self._model

    def available(self) -> bool:
        """Is Ollama up with this model pulled?

        Checked before a run so a book is not half-described before anyone
        finds out, and so the stage can report something better than a
        connection error from the middle of figure forty.
        """
        try:
            with urllib.request.urlopen(f"{self._host}/api/tags", timeout=5) as r:
                tags = json.load(r)
        except (urllib.error.URLError, OSError, ValueError):
            return False
        names = {m.get("name", "") for m in tags.get("models", [])}
        # Ollama reports "qwen3-vl:2b"; tolerate a bare name without the tag.
        return self._model in names or any(
            n.split(":")[0] == self._model.split(":")[0] for n in names
        )

    def describe(
        self, image: bytes, *, caption: str | None, context: str | None
    ) -> str:
        payload = json.dumps(
            {
                "model": self._model,
                "prompt": build_prompt(caption, context),
                "images": [base64.b64encode(image).decode()],
                "stream": False,
                # Qwen3 reasons by default, which here is hundreds of tokens
                # of deliberation before a four-sentence answer.
                "think": False,
                "keep_alive": KEEP_ALIVE,
                "options": {
                    # Omitted entirely when there is no cap, rather than sent
                    # as a sentinel, so Ollama applies its own default.
                    **(
                        {"num_predict": self._num_predict}
                        if self._num_predict
                        else {}
                    ),
                    **({"num_ctx": self._num_ctx} if self._num_ctx else {}),
                    # Low, not zero: these are descriptions of fact, and the
                    # variety a high temperature buys is variety in accuracy.
                    "temperature": 0.2,
                },
            }
        ).encode()

        request = urllib.request.Request(
            f"{self._host}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as r:
                body = json.load(r)
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise DescribeError(f"Could not reach Ollama at {self._host}: {e}") from e

        described = clean(
            body.get("response", ""), max_sentences=self._max_sentences
        )
        if not described:
            raise DescribeError("The model returned nothing usable.")
        return described
