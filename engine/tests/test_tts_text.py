"""Turning printed text into text a voice reads correctly."""
import pytest

from book_narrator_engine.pipeline.tts_text import normalise, roman_to_int, year_to_words


@pytest.mark.parametrize(
    "n,expected",
    [
        (1859, "eighteen fifty-nine"),
        (1984, "nineteen eighty-four"),
        (1066, "ten sixty-six"),
        (1900, "nineteen hundred"),
        (1905, "nineteen oh five"),
        (2000, "two thousand"),
        (2005, "two thousand five"),
        (2026, "twenty twenty-six"),
    ],
)
def test_years_read_as_people_say_them(n, expected):
    assert year_to_words(n) == expected


@pytest.mark.parametrize(
    "s,expected", [("IV", 4), ("XIII", 13), ("IX", 9), ("L", 50), ("MCMLXXXIV", 1984)]
)
def test_roman_numerals(s, expected):
    assert roman_to_int(s) == expected


@pytest.mark.parametrize("s", ["", "ABC", "hello", "4"])
def test_roman_rejects_non_numerals(s):
    assert roman_to_int(s) is None


def test_year_is_expanded_at_the_end_of_a_sentence():
    """A trailing full stop must not block expansion - this was a real bug."""
    assert normalise("Darwin published in 1859.") == "Darwin published in eighteen fifty-nine."


def test_a_number_with_a_thousands_comma_is_not_a_year():
    assert normalise("He owned 1,984 sheep.") == "He owned 1,984 sheep."


def test_a_decimal_is_not_a_year():
    assert "1415" in normalise("Pi is roughly 3.1415 exactly.")


@pytest.mark.parametrize(
    "text,fragment",
    [
        ("Dr. Smith arrived.", "Doctor Smith"),
        ("Mr. and Mrs. Bennet.", "Mister and Missus"),
        ("e.g. this thing.", "for example"),
        ("i.e. that thing.", "that is"),
        ("See Fig. 3 now.", "Figure 3"),
        ("Read Vol. II here.", "Volume"),
        ("It rose 50% today.", "50 percent"),
        ("St. Paul walked.", "Saint Paul"),
        ("Salt & pepper.", "Salt and pepper"),
    ],
)
def test_abbreviations_and_symbols_are_expanded(text, fragment):
    assert fragment in normalise(text)


def test_roman_numeral_expanded_only_after_a_chapter_keyword():
    assert "Chapter 4" in normalise("Dr. Smith read Chapter IV carefully.")
    # A bare capital I must not become the number 1.
    assert normalise("I went home.") == "I went home."


def test_currency_is_spoken_after_the_amount():
    assert "5 pounds" in normalise("It costs £5.")
    assert "20 dollars" in normalise("It costs $20.")


def test_urls_and_emails_are_not_spelled_out():
    assert normalise("Go to https://example.com/x now.") == "Go to a web link now."
    assert "an email address" in normalise("Write to a@b.com please.")


def test_verse_numbers_are_silent_by_default():
    """Giles numbers every paragraph of The Art of War. Announcing each one breaks
    the spell, and the reader still shows the number on the page, so nothing is
    lost by leaving it out of the audio."""
    assert normalise("1. Sun Tzu said this.") == "Sun Tzu said this."
    assert normalise("IV. The general must be wise.") == "The general must be wise."
    assert normalise("(3) Consider the ground.") == "Consider the ground."


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("skip", "Sun Tzu said this."),
        ("point", "Point one. Sun Tzu said this."),
        ("number", "One. Sun Tzu said this."),
    ],
)
def test_enumerator_mode_is_switchable(mode, expected):
    assert normalise("1. Sun Tzu said this.", enumerators=mode) == expected


def test_a_year_opening_a_sentence_is_not_an_enumerator():
    assert "eighteen fifty-nine" in normalise("1859. A notable year.")


def test_a_chapter_heading_keeps_its_numeral():
    assert normalise("Chapter III. Attack by Stratagem.").startswith("Chapter 3.")


def test_empty_input_is_safe():
    assert normalise("") == ""
    assert normalise(None) == ""


def test_display_text_is_never_mutated_in_place():
    """normalise must be pure - the printed form has to stay pristine."""
    original = "Dr. Smith in 1859."
    normalise(original)
    assert original == "Dr. Smith in 1859."
