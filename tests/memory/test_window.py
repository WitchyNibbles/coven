"""`window.around`: a long line cut around the words, never over the limit."""

import pytest

from coven.memory import window

LIMIT = 200


def test_a_line_within_the_limit_is_returned_cleaned_and_whole() -> None:
    assert window.around("a  b\tc", ("zzz",), LIMIT) == "a b c"


def test_a_line_without_an_occurrence_is_cut_from_its_start() -> None:
    text = "x" * 500
    assert window.around(text, ("zzz",), LIMIT) == "x" * 197 + "..."


def test_the_window_holds_as_many_words_as_it_can_and_the_first_one_wins() -> None:
    text = "alpha " + "x" * 600 + " beta " + "y" * 20 + " gamma " + "z" * 600 + " alpha"
    shown = window.around(text, ("alpha", "beta", "gamma"), LIMIT)
    assert "beta" in shown
    assert "gamma" in shown
    assert "alpha" not in shown
    assert len(shown) <= LIMIT


def test_a_word_longer_than_the_window_still_gives_a_window_at_its_start() -> None:
    text = "x" * 50 + "w" * 400 + "x" * 50
    shown = window.around(text, ("w" * 400,), LIMIT)
    assert len(shown) <= LIMIT
    assert "w" in shown


def test_the_dots_are_counted_and_only_where_the_line_was_cut() -> None:
    text = "alpha" + "x" * 500
    shown = window.around(text, ("alpha",), LIMIT)
    assert shown.startswith("alpha")
    assert shown.endswith("...")
    assert len(shown) == LIMIT
    tail = "x" * 500 + "alpha"
    shown = window.around(tail, ("alpha",), LIMIT)
    assert shown.startswith("...")
    assert shown.endswith("alpha")
    assert len(shown) == LIMIT


def test_a_match_near_an_end_does_not_leave_three_characters_cut_off() -> None:
    text = "ab" + "x" * 50 + "alpha" + "y" * 300
    shown = window.around(text, ("alpha",), LIMIT)
    assert shown.startswith("ab")


def test_the_match_is_found_in_the_text_as_printed_when_folding_changes_the_length() -> None:
    text = "\u00df" * 400 + " \ufb01sh " + "\u00df" * 400
    shown = window.around(text, ("fish",), LIMIT)
    assert "\ufb01sh" in shown
    assert len(shown) <= LIMIT


def test_a_decomposed_accent_stays_with_its_letter() -> None:
    text = "x" * 500 + "cafe\u0301" + "x" * 500
    shown = window.around(text, ("cafe",), LIMIT)
    assert "cafe\u0301" in shown


def test_a_long_line_is_cut_in_linear_time() -> None:
    text = ("ab " * 400_000) + "needle " + ("cd " * 400_000)
    shown = window.around(text, ("needle", "ab", "cd"), LIMIT)
    assert "needle" in shown
    assert len(shown) <= LIMIT


@pytest.mark.parametrize("word", ["a", "ab"])
def test_a_word_that_is_everywhere_is_cheap(word: str) -> None:
    text = "ab" * 500_000
    assert len(window.around(text, (word,), LIMIT)) <= LIMIT
