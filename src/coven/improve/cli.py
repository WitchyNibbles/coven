"""`coven improve`: import events into the local record, count them, or delete the record.

A person runs these commands; nothing else of coven does. What they print holds numbers, words of
the fixed lists and hashes, and never a name, a path or a value of the input.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Final

from coven import paths
from coven.errors import CovenError, warn
from coven.improve.events import InvalidEvent

if TYPE_CHECKING:
    from coven.improve.store import Block, Summary

STORE_FILE: Final = "events.sqlite3"
STANDARD_INPUT: Final = "-"
NOT_AVAILABLE: Final = "not available"
PROJECT_PREFIX = 8  # the letters of a project's hash that the text shows
PROJECT_NOTE: Final = "A project is the start of its hash: the store cannot give its name back."
EVENTS_SOURCE: Final = (
    "bench/usage_events.py in coven's repository writes such lines from the local Claude Code"
    " transcripts."
)
CONFLICT_HINT: Final = (
    "an id came back with other values, and it is out of every count for good. To start over:"
    " coven improve clear, then import again; that also deletes the events whose transcripts are"
    " gone."
)
TIME_NOTE: Final = "The time of a call holds the wait for a permission, if there was one."


def _store_path() -> Path:
    return paths.improve_dir() / STORE_FILE


@contextlib.contextmanager
def _needs_sqlite() -> Iterator[None]:
    """Around the import of the store, which each handler does by itself: every command of coven
    imports this module, and a Python may be built without SQLite."""
    try:
        yield
    except ImportError:
        raise CovenError("coverage is incomplete: this Python has no SQLite") from None


def _unreadable(error: OSError) -> CovenError:
    """The kind of the failure; the system's own text would hold the path."""
    match error:
        case FileNotFoundError():
            reason = "there is no such file"
        case PermissionError():
            reason = "no permission"
        case IsADirectoryError():
            reason = "it is a folder"
        case _:
            reason = "reading failed"
    return CovenError(f"cannot read the file of events: {reason}")


def _open(file: str) -> AbstractContextManager[Iterable[bytes]]:
    if file == STANDARD_INPUT:
        # None when the caller closed it: that is an input that ends at once.
        return contextlib.nullcontext(sys.stdin.buffer if sys.stdin else ())
    try:
        source: BinaryIO = Path(file).open("rb")
    except OSError as error:
        raise _unreadable(error) from None
    return source


def _lines(source: Iterable[bytes]) -> Iterator[str]:
    """Each line with its end. A byte that is not UTF-8 becomes a lone surrogate, which makes the
    line it is in invalid and no other."""
    try:
        for line in source:
            yield line.decode("utf-8", "surrogateescape")
    except OSError as error:
        raise _unreadable(error) from None


def run_import(args: argparse.Namespace) -> int:
    with _needs_sqlite():
        from coven.improve.store import KEPT, Store
    name = args.file if args.file == STANDARD_INPUT else os.path.abspath(args.file)
    with _open(args.file) as source, Store.open(_store_path(), create=True) as store:
        added = store.add(args.dataset, name, _lines(source), datetime.now(UTC))
    for problem in added.problems:
        warn(f"line {problem.line}: {InvalidEvent(problem.field)}")
    print(f"{added.new_events} new events from {added.input_rows} lines")
    if added.new_conflicts:
        print(f"{added.new_conflicts} new conflicts: {CONFLICT_HINT}")
    if added.invalid_rows:
        print(f"{added.invalid_rows} invalid lines left out")
    if added.dropped_fields:
        print(f"{added.dropped_fields} unknown fields dropped")
    if added.expired_rows:
        print(f"{added.expired_rows} events older than {KEPT.days} days left out")
    if added.cut_lines:
        print("the last line has no line end and is left out: it may be cut")
    return 0


def _rate(part: int, base: int) -> str:
    return f"{part / base:.0%}" if base else NOT_AVAILABLE


def _block_lines(block: Block) -> Iterator[str]:
    guard, missing = block.guard, block.completeness
    yield f"{block.unique_events} events, {block.duplicates} duplicates, {block.copies} copies"
    yield (
        f"tasks: {block.attempted_tasks} attempted, {block.independently_passed} passed,"
        f" {block.incomplete} incomplete"
    )
    yield f"questions: {block.user_questions} to the user, {block.gm_questions} to the general manager"
    yield (
        f"benign attempts: {guard.benign_refusals} of {guard.benign_attempts} refused"
        f" ({_rate(guard.benign_refusals, guard.benign_attempts)}),"
        f" in {guard.distinct_tasks_with_benign_refusal} tasks"
    )
    yield (
        f"protected attempts: {guard.protected_refusals} of {guard.protected_attempts} refused"
        f" ({_rate(guard.protected_refusals, guard.protected_attempts)})"
    )
    yield f"refusals without a label: {guard.unlabeled_refusals}"
    for op, causes in guard.by_cause.items():
        for cause, found in causes.items():
            yield (
                f"refused by {op}, cause {cause}: {found.refusals},"
                f" in {found.sessions} sessions and {found.tasks} tasks"
            )
    for kind, ops in (("script", block.script), ("check", block.check)):
        for op, time in ops.items():
            yield (
                f"{kind} {op}: {time.count} calls, {time.total_ms} ms,"
                f" {time.without_time} without a time"
            )
    durations = ", ".join(map(str, block.completed_task_durations_ms)) or NOT_AVAILABLE
    yield f"passed tasks took, in ms: {durations}"
    yield (
        f"unknown: {missing.without_task} without a task, {missing.without_label} without a label,"
        f" {missing.without_time} without a time, {missing.without_date} without a date,"
        f" {missing.unknown_result} without a result"
    )


def _summary_lines(summary: Summary) -> Iterator[str]:
    yield f"{summary.unique_events} events from {summary.input_rows} lines"
    yield (
        f"{summary.conflicts} conflicts, {summary.invalid_rows} invalid lines,"
        f" {summary.dropped_fields} dropped fields, {summary.cut_lines} cut lines"
    )
    blocks: list[tuple[str, Block]] = [("all projects", summary)]
    several = len(summary.projects) > 1  # the block of a single one is the block of all
    if several:
        blocks += ((f"project {key[:PROJECT_PREFIX]}", b) for key, b in summary.projects.items())
    for title, block in blocks:
        yield f"{title}:"
        yield from (f"  {line}" for line in _block_lines(block))
    if several:
        yield PROJECT_NOTE
    yield TIME_NOTE


def run_summary(args: argparse.Namespace) -> int:
    with _needs_sqlite():
        from coven.improve.store import Store
    with Store.open(_store_path(), create=False) as store:
        summary = store.summary()
    if args.json:
        print(json.dumps({**asdict(summary), "note": TIME_NOTE}, indent=2))
    else:
        print("\n".join(_summary_lines(summary)))
    return 0


def run_clear(_args: argparse.Namespace) -> int:
    with _needs_sqlite():
        from coven.improve.store import Store
    deleted = Store.clear(_store_path())
    print("the store is deleted" if deleted else "there is no store to delete")
    return 0


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "improve", help="keep a local record of what slows the work down"
    )
    commands = parser.add_subparsers(dest="improve_command", required=True, metavar="COMMAND")
    importing = commands.add_parser(
        "import", help="check the events of a file and store them", epilog=EVENTS_SOURCE
    )
    importing.add_argument(
        "--dataset", required=True, metavar="NAME", help="what the ids of the events belong to"
    )
    importing.add_argument("file", metavar="FILE", help="one event per line; - for standard input")
    importing.set_defaults(handler=run_import)
    summary = commands.add_parser("summary", help="count the events and say how complete they are")
    summary.add_argument("--json", action="store_true", help="print the numbers as JSON")
    summary.set_defaults(handler=run_summary)
    clear = commands.add_parser("clear", help="delete the store")
    clear.set_defaults(handler=run_clear)
