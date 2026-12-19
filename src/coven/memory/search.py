"""`coven memory search WORD...`: the entries of the memory store that hold the words.

Agents read the output and then open an entry with the Read tool, so it is short and exact: the
absolute path alone on its line, the description, the lines that hold the words with the number
each has in the file, and the folders that were searched. The search only reads: no index, no
cache, no log, nothing written.
"""

from __future__ import annotations

import argparse
import os
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from coven.config import load_config
from coven.errors import CovenError
from coven.memory import entries, keys, store
from coven.text import one_line

MAX_ENTRIES: Final = 10
MAX_LINES: Final = 3
TEXT_LIMIT: Final = 200
PATH_LIMIT: Final = 4096  # a path is never cut short on purpose: only a hostile one reaches this
ENTRY_SUFFIX: Final = ".md"
FLAT_FOLDERS: Final = ("user", "systems")
PROJECTS: Final = "projects"
FRONT_MATTER_FENCE: Final = "---"
NO_DESCRIPTION: Final = "(no description)"


@dataclass(frozen=True)
class Found:
    """One entry that holds at least one of the words.

    `held` is how many of the words the entry holds, in its description and its text; `lines` are
    the (number in the file, text) of the lines that hold the most words, in file order. The front
    matter is never among them.
    """

    path: Path
    description: str | None
    held: int
    lines: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class _Ranked:
    found: Found
    best_line: int  # the most words that one line holds


def fold(text: str) -> str:
    """`text` as the search compares it: no accents, no case (NFKD, marks dropped, casefold)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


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


def split_words(arguments: Sequence[str]) -> tuple[str, ...]:
    """`typed_words`, folded for the comparison."""
    return tuple(fold(word) for word in typed_words(arguments))


# ---- what is read -----------------------------------------------------------------------


def _unreadable(path: Path, error: OSError) -> CovenError:
    return CovenError(f"cannot read {path}: {error.strerror or error}")


def _check_store(root: Path) -> None:
    if not root.exists():
        raise CovenError(f"no memory store at {root}; run coven memory init")
    if not store.is_store(root):
        raise CovenError(f"{root} is not a coven memory store; run coven memory init")


def _is_entry(item: os.DirEntry[str]) -> bool:
    """A real file (a link is not followed) named like an entry."""
    return (
        item.name.endswith(ENTRY_SUFFIX)
        and item.name not in entries.NOT_ENTRIES
        and item.is_file(follow_symlinks=False)
    )


def _entry_files(folder: Path) -> list[Path]:
    """The entries directly in `folder`, by name; none when it is missing or is a link."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    try:
        with os.scandir(folder) as scan:
            names = sorted(item.name for item in scan if _is_entry(item))
    except OSError as error:
        raise _unreadable(folder, error) from error
    return [folder / name for name in names]


def _all_projects(projects: Path) -> list[Path]:
    try:
        with os.scandir(projects) as scan:
            names = sorted(item.name for item in scan if item.is_dir(follow_symlinks=False))
    except OSError as error:
        raise _unreadable(projects, error) from error
    return [projects / name for name in names]


def _project_folders(root: Path, key: str, *, everywhere: bool) -> list[Path]:
    projects = root / PROJECTS
    if projects.is_symlink() or not projects.is_dir():
        return []
    if everywhere:
        return _all_projects(projects)
    return [projects / key] if key else []


def _read(path: Path) -> str:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError as error:
        raise _unreadable(path, error) from error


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


def _rank(path: Path, text: str, words: Sequence[str]) -> _Ranked | None:
    """The entry at `path` as a result, or None when it holds none of the words."""
    lines = text.split("\n")
    description = entries.parse_frontmatter(text).get("description")
    held = _present(description, words) if description else frozenset[str]()
    best = len(held)
    matching: list[tuple[int, str, int]] = []
    for index in range(_body_start(lines), len(lines)):
        present = _present(lines[index], words)
        if present:
            matching.append((index + 1, lines[index], len(present)))
            held |= present
            best = max(best, len(present))
    if not held:
        return None
    return _Ranked(Found(path, description, len(held), _richest(matching)), best)


def entry_paths(root: Path, key: str, *, everywhere: bool) -> Iterator[Path]:
    """The entries of `user/`, `systems/` and the project `key`, or of every project."""
    for name in FLAT_FOLDERS:
        yield from _entry_files(root / name)
    for folder in _project_folders(root, key, everywhere=everywhere):
        yield from _entry_files(folder)


def search(root: Path, words: Sequence[str], key: str, *, everywhere: bool) -> list[Found]:
    """The entries that hold any of the (folded) words, best first.

    The order: most words held, then most words on one line, then the path. `key` is the project
    searched; `everywhere` searches every project instead. `CovenError` when `root` is no store or
    something in it cannot be read.
    """
    _check_store(root)
    ranked = [
        found
        for path in entry_paths(root, key, everywhere=everywhere)
        if (found := _rank(path, _read(path), words))
    ]
    ranked.sort(key=lambda item: (-item.found.held, -item.best_line, str(item.found.path)))
    return [item.found for item in ranked]


# ---- what is printed --------------------------------------------------------------------


def scope_text(key: str, *, everywhere: bool) -> str:
    """Which folders were searched, for the last line of the output."""
    if everywhere:
        return "user/, systems/ and all projects"
    return f"user/, systems/ and {PROJECTS}/{one_line(key, TEXT_LIMIT)}/; --all adds the other projects"


def _entry_lines(found: Found, total: int) -> list[str]:
    partial = f" (partial: {found.held} of {total} words)" if found.held < total else ""
    description = one_line(found.description or "", TEXT_LIMIT) or NO_DESCRIPTION
    return [
        f"{one_line(str(found.path), PATH_LIMIT)}{partial}",
        f"  {description}",
        *(f"  {number}: {one_line(text, TEXT_LIMIT)}" for number, text in found.lines),
    ]


def _left_out(count: int) -> str:
    noun = "entry" if count == 1 else "entries"
    return f"{count} more {noun} left out; add a word to narrow it down"


def report(found: Sequence[Found], words: Sequence[str], scope: str) -> list[str]:
    """The lines to print: the first MAX_ENTRIES results, what was left out, what was searched."""
    lines: list[str] = []
    if not found:
        lines.append(f"no entry holds any of: {one_line(' '.join(words), TEXT_LIMIT)}")
    for entry in found[:MAX_ENTRIES]:
        lines.extend(_entry_lines(entry, len(words)))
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
    found = search(root, split_words(args.words), key, everywhere=args.all)
    for line in report(found, typed, scope_text(key, everywhere=args.all)):
        print(line)
    return 0
