"""What coven costs and asks, counted from the local Claude Code transcripts.

Run it from anywhere, with the system `python3`:

    python3 bench/usage_report.py --since 2026-11-23 --until 2026-12-18 [--projects DIR] [--store DIR]
        [--no-amounts]

Both days count in full, in UTC, by the time of the message or call. The projects folder defaults to
`${CLAUDE_CONFIG_DIR:-~/.claude}/projects`; the store is `memory_path` of `~/.config/coven/config.json`,
else `~/coven-memory`. Sessions are counted as they are read, none is kept.

The report holds numbers and the fixed role names only: no transcript text, project name, path,
model name or agent name that is not one of `ROLES`.

`--no-amounts` is for output that goes into a public file: it prints no money (no USD column, no
cost per finished task) and the heading says the shares are of cost at list prices. Everything else
stays.
"""

import argparse
import json
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import NoReturn

from prices import LONG_CONTEXT_TOKENS, READ_ON, context_tokens, message_cost
from usage_transcripts import ROLES, Call, Session, read_sessions

SENT_MESSAGE_HEAD = 200
QUESTION_LENGTH = 300
MAX_WAIT = timedelta(hours=2)
SECONDS_PER_HOUR = 3600
QUESTION = "QUESTION"
PROD_STEP = "PROD-STEP"
# `DONE ` and what follows it up to the first colon or line end: the task ids are at its start.
DONE = re.compile(r"\bDONE (?P<rest>[^:\n]*)")
# An id ends on a word character; a dot inside it stays (`shop/26.2`), one after it does not.
TASK_ID = r"[\w-]+/[\w-]+(?:\.[\w-]+)*"
TASK_LIST = re.compile(rf"{TASK_ID}(?:\s*(?:,|&|\+|\band\b)\s*{TASK_ID})*")
WAIT = re.compile(r"\bsleep \d|--watch\b|\btail -f\b|\buntil\b.*\bdo\b")
SEARCH_COMMAND = re.compile(r"\b(?:rg|grep)\b")
COVEN_SEARCH = "coven memory search"
SEARCH_TOOLS = ("Grep", "Glob")
# Each pattern is a chore the PM asked the user to allow when it could have done it itself.
# A question that holds a decision must match none of them.
CHORES = (
    re.compile(r"git (-C \S+ )?fetch", re.IGNORECASE),  # fetching
    re.compile(r"refresh (my|your) origin", re.IGNORECASE),  # fetching
    re.compile(r"git push", re.IGNORECASE),  # pushing
    re.compile(r"push (my|the|this|one more)", re.IGNORECASE),  # pushing
    re.compile(r"gh pr (create|edit|ready)", re.IGNORECASE),  # opening or editing a PR
    re.compile(r"open the (two |three )?PRs?", re.IGNORECASE),  # opening or editing a PR
    re.compile(
        r"(update|edit|change) the (text|title|body|description) of", re.IGNORECASE
    ),  # opening or editing a PR
    re.compile(r"git merge", re.IGNORECASE),  # merging the base
    re.compile(
        r"merge \S+ into (my|the|this) (feature )?branch", re.IGNORECASE
    ),  # merging the base
    re.compile(r"\bgh run\b", re.IGNORECASE),  # CI
    re.compile(r"re-?run (the )?(failed )?(CI|check|job|workflow)", re.IGNORECASE),  # CI
    re.compile(r"CI logs?", re.IGNORECASE),  # CI
    re.compile(r"pm-permissions", re.IGNORECASE),  # a refusal by the hook
)


@dataclass(frozen=True)
class Window:
    """From the first day to the last, both in full, in UTC."""

    since: date
    until: date

    def contains(self, moment: datetime) -> bool:
        return self.since <= moment.astimezone(UTC).date() <= self.until


@dataclass(frozen=True)
class RoleUsage:
    sessions: int
    dollars: float
    long_context_requests: int
    wait_hours: float


@dataclass(frozen=True)
class Count:
    """A number of calls and how many of them failed."""

    total: int = 0
    failed: int = 0


@dataclass(frozen=True)
class RoleMemory:
    """The lookups in the memory store: searches, every other call that names it, and reads."""

    searches: Count = Count()
    other: Count = Count()
    reads_after_search: int = 0


@dataclass(frozen=True)
class Report:
    window: Window
    roles: Mapping[str, RoleUsage]
    unpriced_messages: int
    finished_tasks: int
    questions: int
    questions_per_pm_session: float
    prod_steps: int
    prod_steps_per_pm_session: float
    chores: int
    memory: Mapping[str, RoleMemory]
    grep_and_glob: Count
    dialogs_asked: int
    dialogs_answered: int
    dialogs_with_recommendation: int
    recommendations_taken: int
    unread_lines: int

    @property
    def dollars(self) -> float:
        return sum(usage.dollars for usage in self.roles.values())

    @property
    def memory_total(self) -> RoleMemory:
        lookups = self.memory.values()
        return RoleMemory(
            _sum_counts(role.searches for role in lookups),
            _sum_counts(role.other for role in lookups),
            sum(role.reads_after_search for role in lookups),
        )


class Lookup(StrEnum):
    SEARCH = "search"
    OTHER = "other"


def _sum_counts(counts: Iterable[Count]) -> Count:
    held = list(counts)
    return Count(sum(c.total for c in held), sum(c.failed for c in held))


def _store_names(store: Path) -> re.Pattern[str]:
    """The store's path as a transcript holds it: absolute, or with `~` or `$HOME` for the home."""
    forms = [str(store)]
    try:
        inside_home = store.relative_to(Path.home())
    except ValueError:
        pass
    else:
        rest = "" if inside_home == Path() else f"/{inside_home}"
        forms += [f"~{rest}", f"$HOME{rest}", f"${{HOME}}{rest}"]
    named = "|".join(re.escape(form) for form in forms)
    # A period ends a sentence when whitespace or the end follows it; `.old` or `.md` goes on the name.
    return re.compile(rf"(?<![\w.-])(?:{named})(?![\w-]|\.\S)")


def _lookup(call: Call, store: re.Pattern[str]) -> Lookup | None:
    if call.tool == "Bash" and COVEN_SEARCH in call.text:
        return Lookup.SEARCH
    if call.tool == "SendMessage" or not store.search(call.text):
        return None  # a message looks nothing up
    searches = call.tool in SEARCH_TOOLS or (
        call.tool == "Bash" and SEARCH_COMMAND.search(call.text) is not None
    )
    return Lookup.SEARCH if searches else Lookup.OTHER


def _waited(call: Call) -> timedelta | None:
    if call.tool != "Bash" or call.ended is None or not WAIT.search(call.text):
        return None
    waited = call.ended - call.at
    return waited if timedelta(0) <= waited <= MAX_WAIT else None


def _head(call: Call) -> str:
    return call.text[:SENT_MESSAGE_HEAD]


def _finished_tasks(call: Call) -> list[str]:
    """The `<project>/<task>` ids a message reports done: those listed right after `DONE `."""
    ids: list[str] = []
    for done in DONE.finditer(_head(call)):
        listed = TASK_LIST.match(done["rest"])
        if listed:
            ids += re.findall(TASK_ID, listed[0])
    return ids


def _is_chore(message: str) -> bool:
    """`message` holds QUESTION in its head; the question runs 300 characters from there."""
    start = message.index(QUESTION)
    asked = message[start : start + QUESTION_LENGTH]
    return any(chore.search(asked) for chore in CHORES)


@dataclass(frozen=True)
class _SessionCalls:
    """What one session's calls inside the window came to, for the PM medians."""

    in_window: int
    questions: int
    prod_steps: int


class _Tally:
    """The sums over every session read so far."""

    def __init__(self, window: Window, store: Path) -> None:
        self._window = window
        self._store = _store_names(store)
        self._sessions: Counter[str] = Counter()
        self._dollars: defaultdict[str, float] = defaultdict(float)
        self._long_requests: Counter[str] = Counter()
        self._waited: defaultdict[str, timedelta] = defaultdict(timedelta)
        self._unpriced = 0
        self._tasks: set[str] = set()
        self._questions_per_pm: list[int] = []
        self._prod_steps_per_pm: list[int] = []
        self._chores = 0
        self._lookups: Counter[tuple[str, Lookup, bool]] = Counter()
        self._reads_after_search: Counter[str] = Counter()
        self._grep_and_glob_calls = 0
        self._grep_and_glob_failed = 0
        self._dialogs_asked = 0
        self._dialogs_answered = 0
        self._dialogs_recommended = 0
        self._recommendations_taken = 0
        self._unread = 0

    def add(self, session: Session) -> None:
        self._unread += session.unread_lines
        messages = self._add_messages(session)
        calls = self._add_calls(session)
        if not (messages or calls.in_window):
            return
        self._sessions[session.role] += 1
        if session.role == "pm":
            self._questions_per_pm.append(calls.questions)
            self._prod_steps_per_pm.append(calls.prod_steps)

    def report(self) -> Report:
        roles = {
            role: RoleUsage(
                self._sessions[role],
                self._dollars[role],
                self._long_requests[role],
                self._waited[role].total_seconds() / SECONDS_PER_HOUR,
            )
            for role in ROLES
        }
        return Report(
            self._window,
            roles,
            self._unpriced,
            len(self._tasks),
            sum(self._questions_per_pm),
            _median(self._questions_per_pm),
            sum(self._prod_steps_per_pm),
            _median(self._prod_steps_per_pm),
            self._chores,
            {role: self._memory_of(role) for role in ROLES},
            Count(self._grep_and_glob_calls, self._grep_and_glob_failed),
            self._dialogs_asked,
            self._dialogs_answered,
            self._dialogs_recommended,
            self._recommendations_taken,
            self._unread,
        )

    def _memory_of(self, role: str) -> RoleMemory:
        return RoleMemory(
            self._count(role, Lookup.SEARCH),
            self._count(role, Lookup.OTHER),
            self._reads_after_search[role],
        )

    def _count(self, role: str, lookup: Lookup) -> Count:
        failed = self._lookups[(role, lookup, True)]
        return Count(failed + self._lookups[(role, lookup, False)], failed)

    def _add_messages(self, session: Session) -> int:
        in_window = [m for m in session.messages if self._window.contains(m.at)]
        for message in in_window:
            cost = message_cost(message.model, message.usage)
            if cost is None:
                self._unpriced += 1
            else:
                self._dollars[session.role] += cost
            if context_tokens(message.usage) > LONG_CONTEXT_TOKENS:
                self._long_requests[session.role] += 1
        return len(in_window)

    def _add_calls(self, session: Session) -> _SessionCalls:
        in_window = 0
        searched = False
        questions = prod_steps = 0
        for call in session.calls:
            lookup = _lookup(call, self._store)
            reads_after_search = call.tool == "Read" and lookup is Lookup.OTHER and searched
            searched = searched or lookup is Lookup.SEARCH
            if not self._window.contains(call.at):
                continue
            in_window += 1
            self._add_call(session.role, call, lookup, reads_after_search)
            if session.role == "pm" and call.tool == "SendMessage":
                is_question = QUESTION in _head(call)
                questions += is_question
                prod_steps += PROD_STEP in _head(call)
                self._chores += is_question and _is_chore(call.text)
                self._tasks.update(_finished_tasks(call))
        return _SessionCalls(in_window, questions, prod_steps)

    def _add_call(
        self, role: str, call: Call, lookup: Lookup | None, reads_after_search: bool
    ) -> None:
        waited = _waited(call)
        if waited is not None:
            self._waited[role] += waited
        if lookup is not None:
            self._lookups[(role, lookup, call.failed)] += 1
        self._reads_after_search[role] += reads_after_search
        if call.tool in SEARCH_TOOLS:
            self._grep_and_glob_calls += 1
            self._grep_and_glob_failed += call.failed
        for dialog in call.dialogs:
            self._dialogs_asked += 1
            self._dialogs_answered += dialog.answered
            self._dialogs_recommended += dialog.recommended
            self._recommendations_taken += dialog.took_recommendation


def _median(values: Sequence[int]) -> float:
    return statistics.median(values) if values else 0


def count(sessions: Iterable[Session], window: Window, store: Path) -> Report:
    """The report over the sessions inside `window`, counted as they come."""
    tally = _Tally(window, store)
    for session in sessions:
        tally.add(session)
    return tally.report()


def _ratio(part: float, whole: float) -> float:
    return part / whole if whole else 0


def _memory_row(label: str, memory: RoleMemory) -> str:
    return (
        f"  {label:<16}{memory.searches.total:>9}{memory.searches.failed:>8}"
        f"{memory.other.total:>7}{memory.other.failed:>8}{memory.reads_after_search:>7}"
    )


def _calls(label: str, count_: Count) -> str:
    return f"  {label}: {count_.total} (failed {count_.failed})"


def _cost_row(label: str, usage: RoleUsage, total: float, *, amounts: bool) -> str:
    share = _ratio(usage.dollars, total)
    dollars = f"{usage.dollars:>12.2f}" if amounts else ""
    return (
        f"  {label:<16}{usage.sessions:>9}{dollars}{share:>8.1%}{usage.long_context_requests:>10}"
    )


def _cost_block(report: Report, *, amounts: bool) -> list[str]:
    """The cost heading, columns and rows; with `amounts` False there is no money in them."""
    total = report.dollars
    if amounts:
        heading = f"Cost (USD; requests are over {LONG_CONTEXT_TOKENS} context tokens)"
        columns = f"  {'role':<16}{'sessions':>9}{'USD':>12}{'share':>8}{'requests':>10}"
    else:
        heading = (
            f"Cost (shares of cost at list prices; requests are over {LONG_CONTEXT_TOKENS} "
            "context tokens)"
        )
        columns = f"  {'role':<16}{'sessions':>9}{'share':>8}{'requests':>10}"
    rows = [_cost_row(role, usage, total, amounts=amounts) for role, usage in report.roles.items()]
    rows.append(_cost_row("total", _all_roles(report), total, amounts=amounts))
    return [heading, columns, *rows]


def _all_roles(report: Report) -> RoleUsage:
    usages = report.roles.values()
    return RoleUsage(
        sum(usage.sessions for usage in usages),
        report.dollars,
        sum(usage.long_context_requests for usage in usages),
        sum(usage.wait_hours for usage in usages),
    )


def _per_task(report: Report, *, amounts: bool) -> list[str]:
    """Finished tasks, and their cost each when `amounts`, and the messages with no price."""
    cost = [f"  cost per finished task: {_ratio(report.dollars, report.finished_tasks):.2f} USD"]
    return [
        f"  finished tasks: {report.finished_tasks}",
        *(cost if amounts else []),
        f"  messages with no price: {report.unpriced_messages}",
    ]


def render(report: Report, *, amounts: bool = True) -> str:
    """The report as text; `amounts` False leaves out every amount of money."""
    lines = [
        *_cost_block(report, amounts=amounts),
        *_per_task(report, amounts=amounts),
        "",
        "Waiting (hours in Bash calls that sleep, watch, tail -f or loop until, ended within 2 hours)",
        *(f"  {role:<16}{usage.wait_hours:>8.2f} h" for role, usage in report.roles.items()),
        "",
        "PM messages (per PM session)",
        f"  QUESTION: {report.questions}, median {report.questions_per_pm_session:g}",
        f"  PROD-STEP: {report.prod_steps}, median {report.prod_steps_per_pm_session:g}",
        "",
        "Chores",
        f"  questions that are a chore: {report.chores} of {report.questions} "
        f"({_ratio(report.chores, report.questions):.1%})",
        "",
        "Memory (other: calls that name the store; reads: Reads in it after a search, a failed one too)",
        f"  {'role':<16}{'searches':>9}{'failed':>8}{'other':>7}{'failed':>8}{'reads':>7}",
        *(
            _memory_row(role, lookups)
            for role, lookups in report.memory.items()
            if lookups != RoleMemory()
        ),
        _memory_row("total", report.memory_total),
        _calls("Grep and Glob calls", report.grep_and_glob),
        "",
        "Dialogs",
        f"  asked {report.dialogs_asked}, answered {report.dialogs_answered}, "
        f"with a recommendation {report.dialogs_with_recommendation}, "
        f"recommendation taken {report.recommendations_taken}",
        "",
        f"window {report.window.since} to {report.window.until} (UTC), prices read {READ_ON}, "
        f"unread lines {report.unread_lines}",
    ]
    return "\n".join(lines) + "\n"


class _UsageError(Exception):
    """What the user typed cannot be used; the message is one line for stderr."""


class _OneLineParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


def _day(text: str) -> date:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a date like 2026-12-18")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a day of the calendar") from None


def default_projects() -> Path:
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(configured) if configured else Path.home() / ".claude") / "projects"


def default_store() -> Path:
    fallback = Path.home() / "coven-memory"
    try:
        config = json.loads((Path.home() / ".config" / "coven" / "config.json").read_text("utf-8"))
    except (OSError, ValueError):
        return fallback
    memory_path = config.get("memory_path") if isinstance(config, dict) else None
    return Path(memory_path).expanduser() if isinstance(memory_path, str) else fallback


@dataclass(frozen=True)
class _Arguments:
    window: Window
    projects: Path
    store: Path
    amounts: bool


def _arguments(argv: Sequence[str] | None) -> _Arguments:
    parser = _OneLineParser(description="Count cost, questions and memory lookups in transcripts.")
    parser.add_argument("--since", type=_day, required=True, help="first day, YYYY-MM-DD, UTC")
    parser.add_argument("--until", type=_day, required=True, help="last day, YYYY-MM-DD, UTC")
    parser.add_argument("--projects", type=Path, help="transcripts folder")
    parser.add_argument("--store", type=Path, help="the memory store")
    parser.add_argument(
        "--no-amounts",
        dest="amounts",
        action="store_false",
        help="print no money: for output that goes into a public file",
    )
    args = parser.parse_args(argv)
    if args.since > args.until:
        raise _UsageError(f"--since {args.since} is after --until {args.until}")
    projects = args.projects or default_projects()
    if not projects.is_dir():
        raise _UsageError(f"projects folder not found: {projects}")
    store = (args.store or default_store()).absolute()
    return _Arguments(Window(args.since, args.until), projects, store, args.amounts)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        arguments = _arguments(argv)
    except _UsageError as error:
        print(f"usage_report: {error}", file=sys.stderr)
        return 2
    report = count(read_sessions(arguments.projects), arguments.window, arguments.store)
    sys.stdout.write(render(report, amounts=arguments.amounts))
    return 0


if __name__ == "__main__":
    sys.exit(main())
