"""Where the elapsed time of the sessions goes: the "Time" section of `usage_report.py`.

Each second between a session's first and last record is in exactly one `Kind`. Calls that run side
by side share it: the second goes to the first kind of `ORDER` that is open. That order puts what
moves the work on before what a change could save, so the report never shows a wait as a loss while
something useful ran next to it. A second that nothing explains is unknown, never a guess.

Sessions are added one at a time. Of each one only numbers, its days and one interval are kept, and
the section holds numbers and the fixed role names only.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

from usage_commands import Does, may_write, new_folder, what_it_does
from usage_transcripts import ROLES, Call, Session, Timeline

MAX_WAIT = timedelta(hours=2)
SECONDS_PER_HOUR = 3600
WAIT = re.compile(r"\bsleep \d|--watch\b|\btail -f\b|\buntil\b.*\bdo\b")


class Kind(StrEnum):
    MODEL = "model"
    WORK = "work"
    CHECKS = "checks"  # the first run; a run again with no edit between is REPEATED
    REPEATED = "repeated"
    POLLING = "polling"
    PERSON = "person"
    REFUSED = "refused"
    BETWEEN_TURNS = "between turns"
    UNKNOWN = "unknown"


class Unknown(StrEnum):
    """Why a second is unknown."""

    UNCLEAR = "unclear commands"
    LONG_WAIT = "waits over two hours"
    NO_RESULT = "calls with no result"
    OTHER = "other"


# The first open one of a second gets it. What none of them explains is unknown for another reason.
ORDER: tuple[Kind | Unknown, ...] = (
    Kind.MODEL,
    Kind.WORK,
    Kind.CHECKS,
    Kind.REPEATED,
    Kind.POLLING,
    Kind.PERSON,
    Kind.REFUSED,
    Kind.BETWEEN_TURNS,
    Unknown.UNCLEAR,
    Unknown.LONG_WAIT,
    Unknown.NO_RESULT,
)
SAVABLE = {
    Kind.POLLING: "polling",
    Kind.REPEATED: "repeated checks",
    Kind.REFUSED: "refused calls",
    Kind.PERSON: "person",
    Kind.BETWEEN_TURNS: "between turns",
    Kind.UNKNOWN: "unknown",
}

# The tools that change no file. Any other one may have: an MCP tool, another agent, a new tool.
READ_ONLY_TOOLS = frozenset(
    {"Read", "Grep", "Glob", "LS", "WebFetch", "WebSearch", "ToolSearch", "AskUserQuestion"}
    | {"TaskOutput", "BashOutput", "TodoWrite"}
)
# These change their file or fail; another tool that fails may have changed something before.
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
BASH_KINDS: Mapping[Does, Kind | Unknown] = {
    Does.CHECK: Kind.CHECKS,
    Does.WAIT: Kind.POLLING,
    Does.WORK: Kind.WORK,
    Does.UNCLEAR: Unknown.UNCLEAR,
}


@dataclass(frozen=True)
class Window:
    """From the first day to the last, both in full, in UTC."""

    since: date
    until: date

    def contains(self, moment: datetime) -> bool:
        return self.since <= moment.astimezone(UTC).date() <= self.until

    @property
    def start(self) -> datetime:
        return datetime.combine(self.since, time.min, UTC)

    @property
    def end(self) -> datetime:
        """The last microsecond: the day after the calendar's last one cannot be written."""
        return datetime.combine(self.until, time.max, UTC)


@dataclass(frozen=True)
class RoleTime:
    """The time of one role's sessions: `kinds` adds up to the session time, and `unknown` to
    the unknown one of them."""

    sessions: int
    kinds: Mapping[Kind, timedelta]
    unknown: Mapping[Unknown, timedelta]
    elapsed: timedelta

    @property
    def session_time(self) -> timedelta:
        return sum(self.kinds.values(), timedelta())


@dataclass(frozen=True)
class TimeReport:
    """`roles` holds only the roles that have a session in the window."""

    roles: Mapping[str, RoleTime]
    total: RoleTime
    refused_calls: int
    incomplete: int
    undated: int
    days: int
    days_without_record: int


@dataclass(frozen=True)
class _Span:
    start: datetime
    end: datetime
    kind: Kind | Unknown


def waited(call: Call) -> timedelta | None:
    """How long a Bash call waited; None when it does not wait, has no end or the machine slept."""
    if call.tool != "Bash" or call.ended is None or not WAIT.search(call.text):
        return None
    length = call.ended - call.at
    return length if timedelta(0) <= length <= MAX_WAIT else None


def _bash_kind(call: Call, ended: datetime) -> Kind | Unknown:
    kind = BASH_KINDS[what_it_does(call.text)]
    slept = kind is Kind.POLLING and ended - call.at > MAX_WAIT  # the machine did, not the command
    return Unknown.LONG_WAIT if slept else kind


def _kind(call: Call) -> Kind | Unknown | None:
    """What a call spends its time on; None when that is not known."""
    if call.ended is None:
        return None
    if call.refused:
        return Kind.REFUSED
    if call.tool == "AskUserQuestion":
        return Kind.PERSON if any(dialog.answered for dialog in call.dialogs) else None
    return _bash_kind(call, call.ended) if call.tool == "Bash" else Kind.WORK


def _may_edit(call: Call) -> bool:
    if call.tool == "Bash":
        return may_write(call.text)
    return call.tool not in READ_ONLY_TOOLS and not (call.tool in EDIT_TOOLS and call.failed)


class _ChecksRun:
    """The checks that ran since the last call that may have changed a file or the folder."""

    def __init__(self) -> None:
        self._commands: set[str] = set()
        self._folder = ""  # not known

    def again(self, call: Call, kind: Kind | Unknown | None) -> bool:
        """Takes the next call of the session in; whether it is a check that already ran."""
        if call.refused:
            return False
        self._follow_folder(call)
        if _may_edit(call):
            self._commands.clear()
            return False
        if kind is not Kind.CHECKS:
            return False
        command = call.text.strip()
        ran = command in self._commands
        self._commands.add(command)
        return ran

    def _follow_folder(self, call: Call) -> None:
        folder = new_folder(call.text) if call.tool == "Bash" else None
        if folder is None:
            return
        if not folder or folder != self._folder:
            self._commands.clear()
        self._folder = folder


def _call_spans(calls: Iterable[Call]) -> Iterator[_Span]:
    """The calls that have an end, but a dialog with no answer."""
    checks = _ChecksRun()
    for call in sorted(calls, key=lambda made: made.at):
        kind = _kind(call)
        if checks.again(call, kind):
            kind = Kind.REPEATED
        if kind is not None and call.ended is not None:
            yield _Span(call.at, call.ended, kind)


def _record_spans(timeline: Timeline) -> Iterator[_Span]:
    found: tuple[tuple[Kind | Unknown, tuple[tuple[datetime, datetime], ...]], ...] = (
        (Kind.MODEL, timeline.model),
        (Kind.BETWEEN_TURNS, timeline.between_turns),
        (Unknown.NO_RESULT, timeline.no_result),
    )
    return (_Span(start, end, kind) for kind, spans in found for start, end in spans)


def _divide(
    spans: Iterable[_Span], start: datetime, end: datetime
) -> dict[Kind | Unknown, timedelta]:
    """The time from `start` to `end`, each moment in the first open one of `ORDER`."""
    edges: list[tuple[datetime, int, Kind | Unknown]] = []
    for span in spans:
        opened, closed = max(span.start, start), min(span.end, end)
        if opened < closed:
            edges += [(opened, 1, span.kind), (closed, -1, span.kind)]
    spent: defaultdict[Kind | Unknown, timedelta] = defaultdict(timedelta)
    open_spans: Counter[Kind | Unknown] = Counter()
    reached = start
    for moment, step, kind in sorted(edges, key=lambda edge: edge[0]):
        spent[_first_open(open_spans)] += moment - reached
        reached = moment
        open_spans[kind] += step
    spent[Unknown.OTHER] += end - reached  # every span is closed by now
    return spent


def _first_open(open_spans: Mapping[Kind | Unknown, int]) -> Kind | Unknown:
    return next((kind for kind in ORDER if open_spans[kind]), Unknown.OTHER)


def _union(intervals: Iterable[tuple[datetime, datetime]]) -> timedelta:
    covered = timedelta()
    reached: datetime | None = None
    for start, end in sorted(intervals):
        begin = start if reached is None else max(start, reached)
        if begin < end:
            covered += end - begin
            reached = end
    return covered


class _Sum:
    """The sessions of one role, or of all of them, added so far."""

    def __init__(self) -> None:
        self._spent: defaultdict[Kind | Unknown, timedelta] = defaultdict(timedelta)
        self._intervals: list[tuple[datetime, datetime]] = []

    def add(
        self, spent: Mapping[Kind | Unknown, timedelta], interval: tuple[datetime, datetime]
    ) -> None:
        self._intervals.append(interval)
        for kind, time_in_it in spent.items():
            self._spent[kind] += time_in_it

    def role_time(self) -> RoleTime:
        unknown = {reason: self._spent[reason] for reason in Unknown}
        kinds = {kind: self._spent[kind] for kind in Kind}
        kinds[Kind.UNKNOWN] = sum(unknown.values(), timedelta())
        return RoleTime(len(self._intervals), kinds, unknown, _union(self._intervals))


class TimeTally:
    """The time of every session added so far, inside one window."""

    def __init__(self, window: Window) -> None:
        self._window = window
        self._total = _Sum()
        self._roles: defaultdict[str, _Sum] = defaultdict(_Sum)
        self._days: set[date] = set()
        self._refused_calls = 0
        self._incomplete = 0
        self._undated = 0

    def add(self, session: Session) -> None:
        timeline = session.timeline
        if timeline is None:
            self._undated += session.unread_lines > 0
            return
        days = {day for day in timeline.days if self._window.since <= day <= self._window.until}
        if not days:
            return
        self._days |= days
        self._incomplete += timeline.ends_in_call or session.unread_lines > 0
        self._refused_calls += sum(
            call.refused and self._window.contains(call.at) for call in session.calls
        )
        self._add_time(session, timeline)

    def _add_time(self, session: Session, timeline: Timeline) -> None:
        start = max(timeline.first, self._window.start)
        end = min(timeline.last, self._window.end)
        spans = [*_record_spans(timeline), *_call_spans(session.calls)]
        spent = _divide(spans, start, end)
        for total in (self._total, self._roles[session.role]):
            total.add(spent, (start, end))

    def report(self) -> TimeReport:
        days = (self._window.until - self._window.since).days + 1
        return TimeReport(
            {role: self._roles[role].role_time() for role in ROLES if role in self._roles},
            self._total.role_time(),
            self._refused_calls,
            self._incomplete,
            self._undated,
            days,
            days - len(self._days),
        )


# --- the printed section --------------------------------------------------------------------------

SHOWN_KINDS = (
    Kind.MODEL,
    Kind.WORK,
    Kind.CHECKS,
    Kind.REPEATED,
    Kind.POLLING,
    Kind.REFUSED,
    Kind.PERSON,
    Kind.BETWEEN_TURNS,
    Kind.UNKNOWN,
)


def _whole_seconds(spent: timedelta) -> str:
    return f"{spent.total_seconds():.0f}"


def _totals_row(label: str, role: RoleTime) -> str:
    session, elapsed = _whole_seconds(role.session_time), _whole_seconds(role.elapsed)
    return f"  {label:<16}{role.sessions:>9}{session:>12}{elapsed:>12}"


def _in_columns(values: Mapping[Kind, str]) -> str:
    return "".join(f"{values[kind]:>{max(10, len(kind) + 2)}}" for kind in SHOWN_KINDS)


def _kinds_row(label: str, role: RoleTime) -> str:
    shown = dict(role.kinds)
    shown[Kind.CHECKS] += shown[Kind.REPEATED]
    return f"  {label:<16}" + _in_columns(
        {kind: _whole_seconds(spent) for kind, spent in shown.items()}
    )


def _reasons(total: RoleTime) -> str:
    parts = (f"{reason} {_whole_seconds(spent)}" for reason, spent in total.unknown.items())
    return "  unknown by reason: " + ", ".join(parts)


def _ranking(total: RoleTime) -> list[str]:
    ranked = sorted(SAVABLE, key=lambda kind: total.kinds[kind], reverse=True)
    rows = [(SAVABLE[kind], total.kinds[kind]) for kind in ranked]
    rows.append(("do nothing", timedelta()))
    whole = total.session_time
    return [
        f"  {label:<16}{spent.total_seconds() / SECONDS_PER_HOUR:>10.2f}"
        f"{spent / whole if whole else 0:>8.1%}"
        for label, spent in rows
    ]


def _coverage(report: TimeReport) -> list[str]:
    attempted = (
        f"  sessions attempted: {report.total.sessions}, of them incomplete: {report.incomplete} "
        "(a line that cannot be read, or the last call has no result)"
    )
    empty = "  no session has a record in this window: nothing was measured"
    undated = f"  sessions outside that count, with no time that can be read: {report.undated}"
    return [
        attempted if report.total.sessions else empty,
        *([undated] if report.undated else []),
        f"  days of the window with no record: {report.days_without_record} of {report.days}",
        "  not seen: the sessions of Codex and OpenCode (only Claude Code's transcripts are read)",
    ]


def _measured(report: TimeReport) -> Sequence[str]:
    rows = [*report.roles.items(), ("total", report.total)]
    return [
        f"  {'role':<16}{'sessions':>9}{'session s':>12}{'elapsed s':>12}",
        *(_totals_row(label, role) for label, role in rows),
        "  session s adds up every session; elapsed s counts the time that sessions share once, so "
        "the first may be larger",
        "",
        "Time by kind (session seconds; checks holds the repeated ones)",
        f"  {'role':<16}" + _in_columns({kind: kind.value for kind in Kind}),
        *(_kinds_row(label, role) for label, role in rows),
        _reasons(report.total),
        f"  refused calls: {report.refused_calls}",
        "",
        "Time that a change could save, at most (session hours, share of session time)",
        *_ranking(report.total),
    ]


def render_time(report: TimeReport) -> list[str]:
    """The section's lines; without a session in the window only its coverage."""
    measured = ["", *_measured(report)] if report.total.sessions else []
    return ["Time", *_coverage(report), *measured]
