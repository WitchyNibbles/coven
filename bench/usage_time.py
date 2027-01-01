"""Where the elapsed time of the sessions goes: the "Time" section of `usage_report.py`.

Each second between a session's first and last record is in exactly one `Kind`. Calls that run side
by side share it: the second goes to the first kind of `ORDER` that is open. That order puts what
moves the work on before what a change could save, so the report never shows a wait as a loss while
something useful ran next to it. A second that nothing explains is unknown, never a guess.

Sessions are added one at a time. Of each one only numbers, its days and one interval are kept, and
the section holds numbers and the fixed role names only.
"""

import re
import shlex
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from enum import StrEnum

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
    UNKNOWN = "unknown"


# The first open kind of a second gets it. UNKNOWN is what no kind here explains.
ORDER = (
    Kind.MODEL,
    Kind.WORK,
    Kind.CHECKS,
    Kind.REPEATED,
    Kind.POLLING,
    Kind.PERSON,
    Kind.REFUSED,
)
SAVABLE = {
    Kind.POLLING: "polling",
    Kind.REPEATED: "repeated checks",
    Kind.REFUSED: "refused calls",
    Kind.PERSON: "person",
    Kind.UNKNOWN: "unknown",
}

# --- which command runs tests or coven's check ----------------------------------------------------

# A command without one of these words is no check; only the others are split into words.
CHECK_HINT = re.compile(r"test|check\.py|jest|\b(?:tox|nox)\b")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?^\s*\2\s*$", re.DOTALL | re.MULTILINE)
COMMAND_ENDS = ";&|()\n"
# What may stand before the program: variables, shell words and programs that start another one.
LEADING = (
    r"(?:\w+=\S*\s+"
    r"|(?:if|then|else|do|while|until|!|env|time|nohup|exec|command|npx)\s+"
    r"|timeout\s+(?:-\S+\s+)*[\d.]+[smhd]?\s+"
    r"|(?:ba|z)?sh\s+-l?c\s+"
    r"|(?:\S*/)?uv\s+run\s+(?:--(?:group|with|extra|python|package|project|directory)\s+\S+\s+"
    r"|-\S+\s+)*)*"
)
CHECK = re.compile(
    LEADING + r"(?:"
    r"(?:(?:\S*/)?python[\d.]*\s+(?:-[A-Za-z]\s+)*)?"
    r"(?:(?:\S*/)?(?:pytest|py\.test|vitest|jest|tox|nox)|(?:\S*/)?(?:\.coven|standard)/check\.py)"
    r"|(?:\S*/)?python[\d.]*\s+-m\s+unittest"
    r"|node\s+(?:\S+\s+)*?--test"
    r"|(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?test"
    r"|(?:go|cargo|make)\s+test"
    r")(?!\S)"
)

# --- which call may have changed a file -----------------------------------------------------------

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
# Another agent works after these, maybe on the same files.
AGENT_TOOLS = ("Agent", "Task", "SendMessage")
# A redirect to a file (not to /dev or /tmp, where output goes), and the usual commands that write.
EDIT_COMMAND = re.compile(
    r"(?<![=>-])>>?(?![>&]|\s*(?:/dev/|/tmp/))"
    r"|\b(?:tee|cp|mv|rm|patch|touch|ln|rsync)\s"
    r"|\bsed\s[^\n]*-\w*i"
    r"|--fix\b|\bprettier\b|\b(?:ruff|cargo|npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:format|fmt)\b"
    r"|\bgit\s[^\n]*\b(?:apply|am|checkout|switch|restore|reset|merge(?!-)|pull|rebase|stash|cherry-pick|revert)\b"
    r"|\b(?:npm|pnpm|yarn|bun|uv|pip)\s+(?:add|install|i|ci|sync|lock|remove)\b"
)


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
    """The time of one role's sessions: `kinds` adds up to the session time."""

    sessions: int
    kinds: Mapping[Kind, timedelta]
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
    kind: Kind


def waited(call: Call) -> timedelta | None:
    """How long a Bash call waited; None when it does not wait, has no end or the machine slept."""
    if call.tool != "Bash" or call.ended is None or not WAIT.search(call.text):
        return None
    length = call.ended - call.at
    return length if timedelta(0) <= length <= MAX_WAIT else None


def _commands(text: str) -> Iterator[str]:
    """The simple commands of a shell line, without here-documents; ValueError when a quote never
    ends. A quoted text stays inside its command, so a check named in one starts none."""
    lexer = shlex.shlex(HEREDOC.sub(r" \3\n", text), posix=True, punctuation_chars=COMMAND_ENDS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    words: list[str] = []
    for word in lexer:
        if word and not word.strip(COMMAND_ENDS):
            yield " ".join(words)
            words = []
        else:
            words.append(word)
    yield " ".join(words)


def _runs_check(text: str) -> bool | None:
    """Whether a command runs tests or coven's check; None when its words cannot be told apart."""
    if not CHECK_HINT.search(text):
        return False
    try:
        return any(CHECK.match(command) for command in _commands(text))
    except ValueError:
        return None


def _bash_kind(call: Call) -> Kind | None:
    check = _runs_check(call.text)
    if WAIT.search(call.text):
        return Kind.POLLING if check is False and waited(call) is not None else None
    if check is None:
        return None
    return Kind.CHECKS if check else Kind.WORK


def _kind(call: Call) -> Kind | None:
    """What a call spends its time on; None when that is not known."""
    if call.ended is None:
        return None
    if call.refused:
        return Kind.REFUSED
    if call.tool == "AskUserQuestion":
        return Kind.PERSON if any(dialog.answered for dialog in call.dialogs) else None
    return _bash_kind(call) if call.tool == "Bash" else Kind.WORK


def _may_edit(call: Call) -> bool:
    if call.refused:
        return False
    if call.tool in EDIT_TOOLS:
        return not call.failed
    return call.tool in AGENT_TOOLS or (
        call.tool == "Bash" and EDIT_COMMAND.search(call.text) is not None
    )


def _call_spans(calls: Iterable[Call]) -> Iterator[_Span]:
    """The calls whose kind is known. A check is repeated when the same command already ran since
    the last call that may have changed a file."""
    checked: set[str] = set()
    for call in sorted(calls, key=lambda made: made.at):
        kind = _kind(call)
        if _may_edit(call):
            checked.clear()
        elif kind is Kind.CHECKS:
            command = call.text.strip()
            if command in checked:
                kind = Kind.REPEATED
            checked.add(command)
        if kind is not None and call.ended is not None:
            yield _Span(call.at, call.ended, kind)


def _divide(spans: Iterable[_Span], start: datetime, end: datetime) -> dict[Kind, timedelta]:
    """The time from `start` to `end`, each moment in the first open kind of `ORDER`."""
    edges: list[tuple[datetime, int, Kind]] = []
    for span in spans:
        opened, closed = max(span.start, start), min(span.end, end)
        if opened < closed:
            edges += [(opened, 1, span.kind), (closed, -1, span.kind)]
    spent = dict.fromkeys(Kind, timedelta())
    open_spans: Counter[Kind] = Counter()
    reached = start
    for moment, step, kind in sorted(edges, key=lambda edge: edge[0]):
        spent[_first_open(open_spans)] += moment - reached
        reached = moment
        open_spans[kind] += step
    spent[Kind.UNKNOWN] += end - reached  # every span is closed by now
    return spent


def _first_open(open_spans: Mapping[Kind, int]) -> Kind:
    return next((kind for kind in ORDER if open_spans[kind]), Kind.UNKNOWN)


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
        self._kinds = dict.fromkeys(Kind, timedelta())
        self._intervals: list[tuple[datetime, datetime]] = []

    def add(self, kinds: Mapping[Kind, timedelta], interval: tuple[datetime, datetime]) -> None:
        self._intervals.append(interval)
        for kind, spent in kinds.items():
            self._kinds[kind] += spent

    def role_time(self) -> RoleTime:
        return RoleTime(len(self._intervals), dict(self._kinds), _union(self._intervals))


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
        spans = [_Span(begun, done, Kind.MODEL) for begun, done in timeline.model]
        kinds = _divide([*spans, *_call_spans(session.calls)], start, end)
        for total in (self._total, self._roles[session.role]):
            total.add(kinds, (start, end))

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
    Kind.UNKNOWN,
)


def _whole_seconds(spent: timedelta) -> str:
    return f"{spent.total_seconds():.0f}"


def _totals_row(label: str, role: RoleTime) -> str:
    session, elapsed = _whole_seconds(role.session_time), _whole_seconds(role.elapsed)
    return f"  {label:<16}{role.sessions:>9}{session:>12}{elapsed:>12}"


def _kinds_row(label: str, role: RoleTime) -> str:
    shown = dict(role.kinds)
    shown[Kind.CHECKS] += shown[Kind.REPEATED]
    return f"  {label:<16}" + "".join(f"{_whole_seconds(shown[kind]):>10}" for kind in SHOWN_KINDS)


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
        f"  {'role':<16}" + "".join(f"{kind:>10}" for kind in SHOWN_KINDS),
        *(_kinds_row(label, role) for label, role in rows),
        f"  refused calls: {report.refused_calls}",
        "",
        "Time that a change could save, at most (session hours, share of session time)",
        *_ranking(report.total),
    ]


def render_time(report: TimeReport) -> list[str]:
    """The section's lines; without a session in the window only its coverage."""
    measured = ["", *_measured(report)] if report.total.sessions else []
    return ["Time", *_coverage(report), *measured]
