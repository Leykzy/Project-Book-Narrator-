"""Turning printed text into text a voice reads correctly.

This is deliberately kept separate from the display text. content/ch_NNN.json stores
what is PRINTED; this module produces what is SPOKEN. Keeping them apart means the
reader shows "1859" on screen while the voice says "eighteen fifty-nine", and that
re-tuning pronunciation later never requires re-segmenting a book or disturbing a
single sentence id.

Stage 5 calls this immediately before synthesis.
"""
from __future__ import annotations

import re

_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
         "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
         "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def _two_digit(n: int) -> str:
    if n < 20:
        return _ONES[n]
    tens, ones = divmod(n, 10)
    return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")


def _three_digit(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    parts = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} hundred")
    if rest:
        parts.append(_two_digit(rest))
    return " ".join(parts)


def year_to_words(n: int) -> str:
    """Read a year the way a person would.

    1859 -> eighteen fifty-nine, not one thousand eight hundred fifty-nine.
    1900 -> nineteen hundred.  2005 -> two thousand five.
    """
    if n < 1000 or n > 2099:
        return _three_digit(n) if n < 1000 else str(n)
    if 2000 <= n <= 2009:
        return "two thousand" + (f" {_ONES[n - 2000]}" if n % 10 else "")
    if n % 100 == 0:
        return f"{_two_digit(n // 100)} hundred"
    high, low = divmod(n, 100)
    if low < 10:
        return f"{_two_digit(high)} oh {_ONES[low]}"
    return f"{_two_digit(high)} {_two_digit(low)}"


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def roman_to_int(s: str) -> int | None:
    s = (s or "").upper()
    if not s or any(c not in _ROMAN_VALUES for c in s):
        return None
    total = 0
    for i, c in enumerate(s):
        v = _ROMAN_VALUES[c]
        nxt = _ROMAN_VALUES.get(s[i + 1]) if i + 1 < len(s) else None
        total += -v if nxt and nxt > v else v
    return total or None


# Expanded before anything else. Order matters: longer forms first so "i.e." is not
# eaten by a rule for "i".
_ABBREV = [
    (r"\be\.\s*g\.", "for example"),
    (r"\bi\.\s*e\.", "that is"),
    (r"\betc\.", "et cetera"),
    (r"\bcf\.", "compare"),
    (r"\bvs\.?\b", "versus"),
    (r"\bviz\.", "namely"),
    (r"\bibid\.", "in the same place"),
    (r"\bet\s+al\.", "and others"),
    (r"\bMr\.", "Mister"),
    (r"\bMrs\.", "Missus"),
    (r"\bMs\.", "Miz"),
    (r"\bDr\.", "Doctor"),
    (r"\bProf\.", "Professor"),
    (r"\bRev\.", "Reverend"),
    (r"\bHon\.", "Honourable"),
    (r"\bSt\.\s+(?=[A-Z])", "Saint "),      # St. Paul - a following capital means a name
    (r"\bCapt\.", "Captain"),
    (r"\bCol\.", "Colonel"),
    (r"\bGen\.", "General"),
    (r"\bSgt\.", "Sergeant"),
    (r"\bLt\.", "Lieutenant"),
    (r"\bFig\.", "Figure"),
    (r"\bFigs\.", "Figures"),
    (r"\bVol\.", "Volume"),
    (r"\bCh(?:ap)?\.", "Chapter"),
    (r"\bpp\.", "pages"),
    (r"\bp\.\s*(?=\d)", "page "),
    (r"\bNo\.\s*(?=\d)", "number "),
    (r"\ba\.\s*m\.", "a.m."),               # left alone; voices handle it
    (r"\bp\.\s*m\.", "p.m."),
]
_ABBREV = [(re.compile(p), r) for p, r in _ABBREV]

_URL = re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")

# A chapter keyword followed by a Roman numeral: "CHAPTER IV" -> "Chapter 4".
# Requiring the keyword avoids turning a stray "I" or "V" into a number.
_ROMAN_AFTER_UNIT = re.compile(
    r"\b(chapter|book|part|canto|section|volume|act|scene)\s+([IVXLCDM]{1,8})\b", re.I
)

# A standalone 4-digit number in the range books use for years.
#
# The leading guard rejects a run that is part of a longer number: the "1415" in
# "3.1415" is preceded by a dot, and "1,984" has no four-digit run at all. The
# trailing guard only rejects a following DIGIT - it must not reject a full stop,
# or "published in 1859." would be left unexpanded because the sentence ends there.
_YEAR = re.compile(r"(?<![\d,.])\b(1[0-9]{3}|20[0-9]{2})\b(?!\d)")

# Currency symbols are written before the amount and spoken after it.
_CURRENCY = [
    (re.compile(r"£\s*([\d,]+(?:\.\d+)?)"), r"\1 pounds"),
    (re.compile(r"\$\s*([\d,]+(?:\.\d+)?)"), r"\1 dollars"),
    (re.compile(r"€\s*([\d,]+(?:\.\d+)?)"), r"\1 euros"),
]

_SYMBOLS = [
    (re.compile(r"\s*%"), " percent"),
    (re.compile(r"\s*&\s*"), " and "),
    (re.compile(r"(?<=\d)\s*°"), " degrees"),
    (re.compile(r"—|–"), ", "),   # em/en dash reads as a pause
]


# A verse or paragraph number opening a line: "1. ", "12) ", "IV. "
_LEADING_ENUMERATOR = re.compile(
    r"^\s*\(?(\d{1,3}|[IVXLCDM]{1,7})[.)]\s+(?=\S)"
)

# What to do with that number when speaking.
#
#   "skip"   drop it. The reader still shows it on the page, so nothing is lost -
#            and the voice reads continuous prose the way the book is meant to
#            sound. This is the default: in The Art of War, Meditations and The
#            Republic every paragraph is numbered, and announcing each one breaks
#            the spell completely.
#   "point"  say "Point one." Useful when the numbering carries real meaning, as
#            in a list of steps.
#   "number" say "One." - the original behaviour, kept so the change is reversible.
ENUMERATOR_MODE = "skip"


def _apply_enumerator(text: str, mode: str) -> str:
    match = _LEADING_ENUMERATOR.match(text or "")
    if not match:
        return text
    rest = text[match.end():]
    if mode == "skip":
        return rest
    token = match.group(1)
    value = int(token) if token.isdigit() else (roman_to_int(token) or 0)
    if not value:
        return rest
    spoken = _three_digit(value)
    if mode == "point":
        return f"Point {spoken}. {rest}"
    return f"{spoken.capitalize()}. {rest}"


def normalise(
    text: str, *, expand_years: bool = True, enumerators: str | None = None
) -> str:
    """Rewrite one sentence into the form a TTS voice should read.

    Never call this on text destined for the screen - the display form must stay
    exactly as printed.
    """
    if not text:
        return ""
    out = _apply_enumerator(text, enumerators or ENUMERATOR_MODE)

    out = _URL.sub("a web link", out)
    out = _EMAIL.sub("an email address", out)

    for pattern, replacement in _ABBREV:
        out = pattern.sub(replacement, out)

    def _roman(m: re.Match) -> str:
        value = roman_to_int(m.group(2))
        return f"{m.group(1)} {value}" if value else m.group(0)

    out = _ROMAN_AFTER_UNIT.sub(_roman, out)

    if expand_years:
        out = _YEAR.sub(lambda m: year_to_words(int(m.group(1))), out)

    for pattern, replacement in _CURRENCY:
        out = pattern.sub(replacement, out)
    for pattern, replacement in _SYMBOLS:
        out = pattern.sub(replacement, out)

    return " ".join(out.split())
