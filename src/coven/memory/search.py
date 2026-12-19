"""`coven memory search WORD...`: the entries of the memory store that hold the words.

Agents read the output and then open an entry with the Read tool, so it is short and exact: the
absolute path alone on its line, the description, the lines that hold the words with the number
each has in the file, and the folders that were searched. The search only reads: no index, no
cache, no log, nothing written.

A line over 200 characters is cut to a window of at most 200, dots included, around the words it
holds (see `window.py`), so the match is what is shown.
"""

from __future__ import annotations

import argparse
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from coven.config import load_config
from coven.errors import CovenError
from coven.memory import entries, folders, keys, store
from coven.memory.window import around, fold
from coven.text import one_line

MAX_ENTRIES: Final = 10
MAX_LINES: Final = 3
TEXT_LIMIT: Final = 200
FRONT_MATTER_FENCE: Final = "---"
NO_DESCRIPTION: Final = "(no description)"
BYTE_ORDER_MARK: Final = "\ufeff"
ODD_NAME: Final = " (odd characters in the name)"
BLANK: Final = "Zs"  # the Unicode category of the blanks (a no-break space, an em space)


@dataclass(frozen=True)
class Found:
    """One entry that holds at least one of the words.

    `held` is how many of the words the entry holds, in its name, its file name, its description
    and its text (the other front matter fields do not count); `lines` are the (number in the
    file, text) of the lines that hold the most words, in file order. The front matter is never
    among them.
    """

    path: Path
    description: str | None
    held: int
    lines: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class _Ranked:
    found: Found
    best_line: int  # the most words that one line holds


def typed_words(arguments: Sequence[str]) -> tuple[str, ...]:
    """The words of the arguments as typed: split at blanks, a word once however it is cased.

    A quoted argument is words, never a phrase. `CovenError` when no word is left.
    """
    seen: dict[str, str] = {}
    for argument in arguments:
        for word in argument.split():
            seen.setdefault(fold(word), word)
    seen.pop("", None)  # a lone accent folds to nothing, and nothing is inside every text
    if not seen:
        raise CovenError("give at least one word to search for")
    return tuple(seen.values())


def folded_words(words: Sequence[str]) -> tuple[str, ...]:
    """The words folded for the comparison."""
    return tuple(fold(word) for word in words)


# ---- what is read -----------------------------------------------------------------------


def _check_store(root: Path) -> None:
    if not root.exists():
        raise CovenError(f"no memory store at {root}; run coven memory init")
    if not store.is_store(root):
        raise CovenError(f"{root} is not a coven memory store; run coven memory init")


def _read(path: Path) -> str:
    """The text of an entry: bytes that are not UTF-8 are replaced, a byte order mark is dropped."""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError as error:
        raise folders.unreadable(path, error) from error
    return text.removeprefix(BYTE_ORDER_MARK)


# ---- what matches -----------------------------------------------------------------------


def _present(text: str, words: Sequence[str]) -> frozenset[str]:
    """The words found inside `text`, both sides folded."""
    folded = fold(text)
    return frozenset(word for word in words if word in folded)


def _body_start(lines: Sequence[str]) -> int:
    """The index of the first line after the front matter; 0 when the text has none."""
    if lines and lines[0].strip() == FRONT_MATTER_FENCE:
        for index, line in enumerate(lines[1:], start=1):
            if line.strip() == FRONT_MATTER_FENCE:
                return index + 1
    return 0


def _richest(matching: list[tuple[int, str, int]]) -> tuple[tuple[int, str], ...]:
    """The MAX_LINES lines with most words (the earlier first when equal), in file order."""
    best = sorted(matching, key=lambda line: (-line[2], line[0]))[:MAX_LINES]
    return tuple((number, text) for number, text, _ in sorted(best))


@dataclass
class _Tally:
    """What an entry holds: the words, and the most that one line (or one name) holds."""

    held: set[str] = field(default_factory=set)
    best_line: int = 0

    def add(self, present: frozenset[str]) -> None:
        self.held |= present
        self.best_line = max(self.best_line, len(present))


def _rank(path: Path, text: str, words: Sequence[str]) -> _Ranked | None:
    """The entry at `path` as a result, or None when it holds none of the words."""
    lines = text.split("\n")
    fields = entries.parse_frontmatter(text)
    description = fields.get("description")
    tally = _Tally()
    # Each of these counts as a line of its own: a name does not join the words of the text.
    for single in (fields.get("name"), path.stem, description):
        if single:
            tally.add(_present(single, words))
    matching: list[tuple[int, str, int]] = []
    for index in range(_body_start(lines), len(lines)):
        present = _present(lines[index], words)
        if present:
            matching.append((index + 1, lines[index], len(present)))
            tally.add(present)
    if not tally.held:
        return None
    found = Found(path, description, len(tally.held), _richest(matching))
    return _Ranked(found, tally.best_line)


def _folder_rank(root: Path, path: Path, key: str) -> int:
    """Where the folder of an entry comes after a tie: user, the project `key`, systems, others."""
    folder, *rest = path.relative_to(root).parts
    if folder == "user":
        return 0
    if folder == folders.PROJECTS:
        return 1 if rest[0] == key else 3
    return 2


def search(root: Path, words: Sequence[str], key: str, *, everywhere: bool) -> list[Found]:
    """The entries that hold any of the (folded) words, best first.

    The order: most words held, then most words on one line, then the folder (`user/`, the project
    `key`, `systems/`, the other projects), then the path; so the cut after MAX_ENTRIES leaves out
    the other projects first and the user's own rules last. `key` is the project searched, also
    with `everywhere`, which searches every project instead. `CovenError` when `root` is no store
    or something in it cannot be read.
    """
    _check_store(root)
    ranked = [
        found
        for path in folders.entry_paths(root, key, everywhere=everywhere)
        if (found := _rank(path, _read(path), words))
    ]
    ranked.sort(
        key=lambda item: (
            -item.found.held,
            -item.best_line,
            _folder_rank(root, item.found.path, key),
            str(item.found.path),
        )
    )
    return [item.found for item in ranked]


# ---- what is printed --------------------------------------------------------------------


def scope_text(key: str, *, everywhere: bool) -> str:
    """Which folders were searched, for the last line of the output."""
    if everywhere:
        return "user/, systems/ and all projects"
    shown = one_line(key, TEXT_LIMIT)
    return f"user/, systems/ and {folders.PROJECTS}/{shown}/; --all adds the other projects"


def _plain(char: str) -> bool:
    return char.isprintable() or unicodedata.category(char) == BLANK


def _shown_path(path: Path) -> str:
    """The path as it is when every character is printable or a blank, so the Read tool opens it;
    otherwise the odd characters escaped, and the line says so."""
    text = str(path)
    if all(_plain(char) for char in text):
        return text
    escaped = "".join(
        char if _plain(char) else char.encode("unicode_escape").decode("ascii") for char in text
    )
    return escaped + ODD_NAME


def _entry_lines(found: Found, total: int, folded: Sequence[str]) -> list[str]:
    partial = f" (partial: {found.held} of {total} words)" if found.held < total else ""
    description = one_line(found.description or "", TEXT_LIMIT) or NO_DESCRIPTION
    return [
        f"{_shown_path(found.path)}{partial}",
        f"  {description}",
        *(f"  {number}: {around(text, folded, TEXT_LIMIT)}" for number, text in found.lines),
    ]


def _left_out(count: int) -> str:
    noun = "entry" if count == 1 else "entries"
    return f"{count} more {noun} left out; add a word to narrow it down"


def report(found: Sequence[Found], words: Sequence[str], scope: str) -> list[str]:
    """The lines to print: the first MAX_ENTRIES results, what was left out, what was searched.

    `words` are the words as typed; a long line is cut around them, folded.
    """
    folded = folded_words(words)
    lines: list[str] = []
    if not found:
        lines.append(f"no entry holds any of: {one_line(' '.join(words), TEXT_LIMIT)}")
    for entry in found[:MAX_ENTRIES]:
        lines.extend(_entry_lines(entry, len(words), folded))
    if len(found) > MAX_ENTRIES:
        lines.append(_left_out(len(found) - MAX_ENTRIES))
    lines.append(f"searched {scope}")
    return lines


def _working_folder() -> Path:
    try:
        return Path.cwd()
    except OSError as error:
        raise CovenError(f"cannot find the working folder: {error.strerror or error}") from error


def run(args: argparse.Namespace) -> int:
    typed = typed_words(args.words)
    key = keys.project_key(_working_folder())
    root = load_config().memory_path
    found = search(root, folded_words(typed), key, everywhere=args.all)
    for line in report(found, typed, scope_text(key, everywhere=args.all)):
        print(line)
    return 0
