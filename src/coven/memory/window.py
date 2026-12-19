"""Folding a text for comparison, and cutting a long line around the words that matched.

A line of the limit or less is printed whole. A longer one is cut to a window of at most the limit,
"..." on each side that was cut included, that holds as many different words as one window can
(the first such window when there are several), with the rest of the room split around them.
The words are found in the folded text and mapped back to the line as printed, since folding can
change the length (`ß` is `ss`, `ﬁ` is `fi`, an accent apart from its letter is dropped).
"""

from __future__ import annotations

import heapq
import unicodedata
from collections.abc import Sequence
from typing import Final

from coven.text import ELLIPSIS, clean

DOTS: Final = len(ELLIPSIS)

type Span = tuple[int, int]  # [start, end) in the line as printed


def fold(text: str) -> str:
    """`text` as the search compares it: no accents, no case (NFKD, marks dropped, casefold)."""
    if text.isascii():  # the same result, without a look at each character
        return text.casefold()
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _folded_with_origins(text: str) -> tuple[str, Sequence[int]]:
    """`fold(text)` and, for each of its characters, the index in `text` of the one it comes from.

    The sequence has one more item than the folded text: the length of `text`.
    """
    if text.isascii():
        return text.casefold(), range(len(text) + 1)
    pieces: list[str] = []
    origins: list[int] = []
    for index, char in enumerate(text):
        piece = char.lower() if char.isascii() else fold(char)
        pieces.append(piece)
        origins.extend([index] * len(piece))
    origins.append(len(text))
    return "".join(pieces), origins


def _spans(folded: str, origins: Sequence[int], word: str) -> list[Span]:
    """Where `word` is in the printed line, by start; an end takes in marks dropped after it."""
    spans: list[Span] = []
    at = folded.find(word)
    while at != -1:
        last = at + len(word)
        spans.append((origins[at], max(origins[last], origins[last - 1] + 1)))
        at = folded.find(word, at + 1)
    return spans


def _reach_ends(start: int, end: int, length: int) -> Span:
    """[start, end) with a side that is DOTS characters or fewer from the line's end moved to it,
    since that side is shown to the end rather than get dots."""
    return (0 if start <= DOTS else start), (length if length - end <= DOTS else end)


def _dots(start: int, end: int, length: int) -> int:
    """How many characters the dots of the sides that [start, end) cuts take."""
    return DOTS * (start > 0) + DOTS * (end < length)


def _fits(start: int, end: int, length: int, limit: int) -> bool:
    """Whether [start, end) fits a window of `limit` with the dots of the sides that are cut."""
    start, end = _reach_ends(start, end, length)
    return end - start + _dots(start, end, length) <= limit


def _first_best_group(spans: list[list[Span]], length: int, limit: int) -> tuple[int, int]:
    """The (start, end) of the first window that holds the most words; (first start, same) if no
    word fits a window."""
    firsts = [word_spans[0][0] for word_spans in spans]
    best_count, best = 0, (min(firsts), min(firsts))
    cursor = [0] * len(spans)
    last = -1
    for start in heapq.merge(*([span[0] for span in word_spans] for word_spans in spans)):
        if start == last:
            continue
        last = start
        count, end = 0, start
        for index, word_spans in enumerate(spans):
            while cursor[index] < len(word_spans) and word_spans[cursor[index]][0] < start:
                cursor[index] += 1
            if cursor[index] == len(word_spans):
                continue
            word_end = word_spans[cursor[index]][1]
            if _fits(start, word_end, length, limit):
                count, end = count + 1, max(end, word_end)
        if count > best_count:
            best_count, best = count, (start, end)
            if count == len(spans):
                break
    return best


def _place(start: int, end: int, length: int, limit: int) -> tuple[int, int]:
    """The window around [start, end): the room left is split on both sides, and a side that is
    DOTS characters or fewer from the line's end goes to the end rather than get dots."""
    start, end = _reach_ends(start, end, length)
    extra = limit - (end - start) - _dots(start, end, length)
    before = min(start, extra // 2)
    after = min(length - end, extra - before)
    before = min(start, extra - after)
    return _reach_ends(start - before, end + after, length)


def around(text: str, words: Sequence[str], limit: int) -> str:
    """`text` cleaned and, when over `limit`, cut to a window around the (folded) words.

    A line without any of the words in it, as printed, is cut from its start.
    """
    line = clean(text)
    length = len(line)
    if length <= limit:
        return line
    folded, origins = _folded_with_origins(line)
    spans = [found for word in words if (found := _spans(folded, origins, word))]
    if not spans:
        return line[: limit - DOTS] + ELLIPSIS
    first, last = _place(*_first_best_group(spans, length, limit), length, limit)
    shown = line[first:last].strip()
    return (ELLIPSIS if first else "") + shown + (ELLIPSIS if last < length else "")
