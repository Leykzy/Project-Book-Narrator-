"""Did the engine actually say the whole sentence? CONTEXT §34.

An autoregressive voice decides for itself when a sentence is over, and now
and then it decides early. One sentence in 1,077 of Art of War came back as
1.8 seconds of audio for 123 characters. Nothing failed: there was audio, it
had a timing, and every "is the chapter complete" check counted it as present.

Pace gives it away. Across those 1,077 sentences normal narration never passed
25 characters a second; the truncated one ran at 67. So a sentence spoken
impossibly fast is asked for again, and if it keeps coming back short it is
split in two, which is what finally gets an awkward one said.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import numpy as np

log = logging.getLogger(__name__)

#: Faster than this is not fast reading, it is missing words.
MAX_CHARS_PER_SECOND = 30.0

#: Below this length the pace of a line says nothing.
MIN_CHARS = 40

#: Whole-sentence attempts before splitting it.
ATTEMPTS = 3


def spoken_length(text: str) -> int:
    """Characters that take time to say. Brackets and dashes do not."""
    return sum(1 for ch in text if ch.isalnum() or ch == " ")


def is_truncated(text: str, samples: np.ndarray, rate: int) -> bool:
    length = spoken_length(text)
    if length < MIN_CHARS or samples.size == 0 or rate <= 0:
        return False
    return length / (samples.size / rate) > MAX_CHARS_PER_SECOND


def halves(text: str) -> tuple[str, str] | None:
    """Split near the middle, at punctuation if there is any close by."""
    middle = len(text) // 2
    reach = len(text) // 4
    for marks in (".;:!?", ",)]", " "):
        cuts = [
            i + 1
            for i in range(max(1, middle - reach), min(len(text) - 1, middle + reach))
            if text[i] in marks and (marks == " " or text[i + 1] == " ")
        ]
        if cuts:
            cut = min(cuts, key=lambda i: abs(i - middle))
            left, right = text[:cut].strip(), text[cut:].strip()
            if left and right:
                return left, right
    return None


def say_all(
    say: Callable[[str], np.ndarray], text: str, rate: Callable[[], int],
    *, _depth: int = 0,
) -> np.ndarray:
    """Say `text`, and do not accept an answer that stopped early."""
    best = np.zeros(0, dtype=np.float32)
    for attempt in range(ATTEMPTS):
        got = say(text)
        if got.size > best.size:
            best = got
        if not is_truncated(text, got, rate()):
            return got
        log.warning(
            "cut short (%.1fs for %d characters), attempt %d: %r",
            got.size / rate(), len(text), attempt + 1, text[:60],
        )
    parts = halves(text) if _depth < 2 else None
    if parts is None:
        return best
    spoken = [say_all(say, part, rate, _depth=_depth + 1) for part in parts]
    if any(s.size == 0 for s in spoken):
        return best
    return np.concatenate(spoken)
