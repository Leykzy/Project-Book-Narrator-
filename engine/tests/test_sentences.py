"""Sentence splitting - the unit the voice speaks and the highlight tracks."""
import pytest

from book_narrator_engine.pipeline.sentences import split_sentences as S


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Dr. Smith went home. He was tired.", 2),
        ("Mr. and Mrs. Bennet were pleased.", 1),
        ("It cost 3.14 dollars. That is cheap.", 2),
        ("See Fig. 3 for details. The rest follows.", 2),
        ("He said “Stop.” Then he left.", 2),
        ("A. B. Smith wrote it. He was famous.", 2),
        ("Wait... what happened? Nothing.", 2),
        ("The U.S. economy grew. Then it fell.", 2),
        ("e.g. this one. And that one.", 2),
        ("What?! Really? Yes.", 3),
        ("One sentence with no terminator", 1),
        ("He paid 50%. She paid more.", 2),
        ("Vol. II, pp. 34-36. The notes follow.", 2),
    ],
)
def test_splits_hard_cases_correctly(text, expected):
    assert len(S(text)) == expected


def test_numbered_paragraph_marker_stays_with_its_sentence():
    """The Art of War, Meditations and The Republic number their paragraphs.

    Treating "1." as a sentence makes the highlight flash on it and the voice
    announce "One." alone. It must stay attached to the text it introduces.
    """
    out = S("1. Sun Tzu said: the art of war is vital to the State.")
    assert len(out) == 1
    assert out[0].startswith("1. Sun Tzu")


def test_roman_enumerator_also_stays_attached():
    out = S("IV. The general must be wise.")
    assert len(out) == 1


def test_a_real_year_still_ends_its_sentence():
    """The enumerator rule must not swallow ordinary numbers mid-sentence."""
    out = S("He was born in 1984. Then he moved away.")
    assert len(out) == 2


def test_no_text_is_lost():
    text = "First one. Second one! Third one? Fourth."
    assert "".join(S(text)).replace(" ", "") == text.replace(" ", "")


def test_empty_input():
    assert S("") == []
    assert S("   ") == []


def test_whitespace_is_normalised():
    assert S("Spread   over\n  lines here.") == ["Spread over lines here."]


def test_dialogue_produces_genuinely_short_sentences():
    """The Republic is 13% short sentences because Glaucon keeps agreeing.

    This is correct behaviour, not over-splitting, and must not be 'fixed'.
    """
    out = S("Yes. True. Certainly. Very true.")
    assert len(out) == 4
