"""Sentence splitting.

This is the quietly important part of the whole engine. A sentence is the unit the
voice speaks, the unit the highlight moves across, and the unit your saved position
points at. Split too eagerly and the highlight stutters mid-thought; split too
rarely and it sits still through a whole paragraph.

Rules and regex, no model. The hard cases are all about a full stop that does not
end a sentence: abbreviations, initials, decimals, ellipses, and quotes that close
after the stop.
"""
from __future__ import annotations

import re

# Abbreviations that take a full stop without ending the sentence. Case matters:
# "No." is a number, "no." is usually not.
_ABBREVIATIONS = {
    # titles
    "mr", "mrs", "ms", "dr", "prof", "rev", "hon", "st", "sr", "jr", "fr", "sgt",
    "capt", "col", "gen", "lt", "maj", "messrs", "mme", "mlle",
    # latin and scholarly
    "e.g", "i.e", "etc", "cf", "al", "ibid", "viz", "vs", "v",
    # references
    "fig", "figs", "no", "nos", "vol", "vols", "ch", "chap", "pp", "p", "ed", "eds",
    "trans", "op", "pt", "sec", "art",
    # months and days
    "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sept", "sep", "oct", "nov", "dec",
    "mon", "tue", "tues", "wed", "thu", "thur", "thurs", "fri", "sat", "sun",
    # places and orgs
    "u.s", "u.k", "u.s.a", "co", "inc", "ltd", "corp", "dept", "univ", "govt",
}

# A terminator, any closing quotes or brackets, then whitespace.
_BOUNDARY = re.compile(r"([.!?…]+)([\"'’”\)\]]*)(\s+)")

# Text immediately before a candidate boundary.
_TRAILING_WORD = re.compile(r"([A-Za-z][A-Za-z.]*)$")
_SINGLE_INITIAL = re.compile(r"(?:^|\s)[A-Z]$")
_DIGIT_BEFORE = re.compile(r"\d$")

# A paragraph that is nothing but a number so far is an enumerator, not a sentence.
# The Art of War, Meditations and The Republic all number their paragraphs, and
# treating "1." as a sentence makes the highlight flash on it and the voice announce
# "One." on its own. Note this tests the WHOLE pending segment, so "He was born in
# 1984. Then he moved." still splits correctly - "He was born in 1984" is not a bare
# number.
_ENUMERATOR = re.compile(r"^\(?(?:\d{1,4}|[ivxlcdm]{1,7}|[IVXLCDM]{1,7}|[a-zA-Z])\)?$")

# The next sentence should start like one: capital, digit, or an opening quote.
_STARTS_SENTENCE = re.compile(r"^[\"'‘“\(\[]?[A-Z0-9—]")


def _is_abbreviation(before: str) -> bool:
    m = _TRAILING_WORD.search(before)
    if not m:
        return False
    word = m.group(1).rstrip(".").lower()
    if word in _ABBREVIATIONS:
        return True
    # "U.S.", "a.m." - a dotted cluster of single letters is never a sentence end.
    return bool(re.fullmatch(r"(?:[a-z]\.)+[a-z]?", m.group(1).lower()))


def split_sentences(text: str) -> list[str]:
    """Split a paragraph into sentences, keeping all original characters.

    Joining the result back together reproduces the input exactly apart from the
    whitespace at the joins, which matters because the display text must stay
    faithful to what is printed on the page.
    """
    text = " ".join((text or "").split())
    if not text:
        return []

    out: list[str] = []
    start = 0
    for m in _BOUNDARY.finditer(text):
        terminator, closers, _ = m.groups()
        end = m.end(2)              # include any closing quote or bracket
        before = text[start:m.start(1)]
        after = text[m.end():]

        if not after:
            continue
        # A pending segment that is only a number or letter is a list marker. Keep it
        # attached to the sentence it introduces.
        if _ENUMERATOR.match(text[start:m.start(1)].strip()):
            continue
        # "..." is a pause inside a sentence far more often than an end.
        if terminator in {"...", "…"} and not _STARTS_SENTENCE.match(after):
            continue
        if terminator == "." and not closers:
            if _is_abbreviation(before):
                continue
            if _SINGLE_INITIAL.search(before):     # "A. B. Smith"
                continue
            if _DIGIT_BEFORE.search(before) and after[:1].isdigit():  # 3.14
                continue
        if not _STARTS_SENTENCE.match(after):
            continue

        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        start = m.end()

    tail = text[start:].strip()
    if tail:
        out.append(tail)
    return out or [text]
