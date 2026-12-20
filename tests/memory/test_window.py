"""`window.around`: a long line cut around the words, never over the limit."""

import time
from collections.abc import Sequence

import pytest

from coven.memory import window
from coven.text import ELLIPSIS, clean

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


def test_a_word_that_fits_with_the_end_of_the_line_in_reach_is_shown_whole() -> None:
    word = "a" * 195
    near_start = "y" + word + "z" * 300
    near_end = "y" * 300 + word + "z"
    assert word in window.around(near_start, [word], LIMIT)
    assert word in window.around(near_end, [word], LIMIT)


def test_the_span_of_a_match_that_ends_inside_a_folded_character_takes_it_in() -> None:
    folded, origins = window._folded_with_origins("Stra\u00dfe")
    assert window._spans(folded, origins, "stras") == [(0, 5)]


def test_the_span_of_half_a_folded_character_is_not_empty() -> None:
    folded, origins = window._folded_with_origins("\u00dfx")
    assert window._spans(folded, origins, "s") == [(0, 1), (0, 1)]


ALPHABET = ("a", "b", "c", "d", "e", " ", " ", "\u00e9", "\u00df", "\ufb01", "e\u0301")
BRUTE_LINES = 500


class _Rng:
    """A fixed-seed generator (a linear congruential one), so the generated lines never change."""

    def __init__(self, seed: int) -> None:
        self._state = seed

    def randint(self, low: int, high: int) -> int:
        """A number from `low` to `high`, both included."""
        self._state = (self._state * 6364136223846793005 + 1442695040888963407) % 2**64
        return low + (self._state >> 33) % (high - low + 1)

    def choice[T](self, options: Sequence[T]) -> T:
        """One of `options`."""
        return options[self.randint(0, len(options) - 1)]


def _generated_line(rng: _Rng) -> str:
    while True:
        line = clean("".join(rng.choice(ALPHABET) for _ in range(rng.randint(210, 440))))
        if 210 <= len(line) <= 400:
            return line


def _generated_words(rng: _Rng, line: str) -> list[str]:
    words: list[str] = []
    for _ in range(rng.randint(1, 4)):
        size = rng.choice([rng.randint(1, 6), rng.randint(1, 199), rng.randint(150, 199)])
        place = rng.choice(["anywhere", "head", "tail"])
        if place == "head":
            start = rng.randint(0, 5)
        elif place == "tail":
            start = max(0, len(line) - size - rng.randint(0, 5))
        else:
            start = rng.randint(0, len(line) - 1)
        word = window.fold(line[start : start + size]).strip()
        if word:
            words.append(word)
    return words


def _brute_force_count(line: str, words: list[str], limit: int) -> int:
    """The most different words a window of `limit` (dots of the cut sides included) can hold."""
    pieces = [window.fold(char) for char in line]
    offsets = [0]
    for piece in pieces:
        offsets.append(offsets[-1] + len(piece))
    folded = "".join(pieces)
    length, best = len(line), 0
    for start in range(length):
        room = limit - len(ELLIPSIS) * (start > 0)
        end = length if length - start <= room else start + room - len(ELLIPSIS)
        inside = folded[offsets[start] : offsets[end]]
        best = max(best, len({word for word in words if word in inside}))
    return best


def test_the_window_holds_what_a_brute_force_window_holds_on_generated_lines() -> None:
    rng = _Rng(20261219)
    started = time.perf_counter()
    for _ in range(BRUTE_LINES):
        line = _generated_line(rng)
        words = _generated_words(rng, line)
        if not words:
            continue
        shown = window.around(line, words, LIMIT)
        inner = shown.removeprefix(ELLIPSIS).removesuffix(ELLIPSIS)
        held = len({word for word in words if word in window.fold(inner)})
        assert len(shown) <= LIMIT, (line, words)
        assert inner in line, (line, words)
        assert held >= _brute_force_count(line, words, LIMIT), (line, words)
    assert time.perf_counter() - started < 2
