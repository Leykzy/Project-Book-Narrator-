"""The passage every TTS model in the benchmark reads. Phase 6.

Chosen to probe the thing that actually matters here: **expressiveness**.
Kokoro already reads flat prose acceptably, so a benchmark of flat prose
would tell us nothing we need. Each line below stresses a different demand,
and the per-sentence timings are reported separately so a model that is fast
on plain narration but collapses on a long clause-heavy sentence is visible
rather than averaged away.

The lines are original text, not quoted from any book, so the recordings can
be shared or attached to an issue without a licensing question.
"""

from __future__ import annotations

#: (id, what it probes, text)
PASSAGE: list[tuple[str, str, str]] = [
    (
        "s1_narration",
        "plain narration — the baseline every model should manage",
        "The house had been empty for eleven years, and the garden had taken "
        "the fence back one slow season at a time.",
    ),
    (
        "s2_question",
        "rising intonation — flat models give this away immediately",
        "But if nobody had lived there since the fire, who had been paying "
        "the water bill?",
    ),
    (
        "s3_emphasis",
        "emotional emphasis — the reason we want Chatterbox at all",
        "She stopped on the path and said it out loud, because saying it "
        "quietly had not worked: I am not going back in there. Not tonight.",
    ),
    (
        "s4_dialogue",
        "two speakers in one line — prosody must shift mid-sentence",
        "\"You promised,\" he said, and she answered, almost gently, \"I "
        "promised I would try.\"",
    ),
    (
        "s5_long",
        "long and clause-heavy — where attention and pacing drift",
        "The report concluded, after four hundred pages of measurements, "
        "interviews, and what the authors politely called inconsistencies in "
        "the record, that the building had never been safe, that everyone "
        "involved had known it was never safe, and that the question of who "
        "would say so first had taken eleven years to answer.",
    ),
]


def total_characters() -> int:
    return sum(len(text) for _, _, text in PASSAGE)


#: Read into the microphone once, to clone from. Longer than the 5-10s the
#: models ask for, so it can be trimmed rather than padded.
REFERENCE_TEXT = (
    "This is a reference recording for voice cloning. I am reading a few "
    "sentences at an even pace, in the voice I would like my audiobooks to "
    "use. The quick brown fox jumps over the lazy dog. There were nineteen "
    "boxes stacked against the far wall, and every one of them was empty."
)
