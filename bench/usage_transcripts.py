"""Local Claude Code transcripts as sessions: who ran, what each message used, what each call did.

A transcript is a file of JSON lines, one file per session. `read_sessions` streams every file
under a projects folder, one at a time, and keeps only what `Session` holds: tool inputs and
results are read, then dropped. Its `Timeline` says when the file has records and when the model
wrote. A line that cannot be used is skipped and counted in
`Session.unread_lines`. The readers of one line's values are public: evals/ reads transcripts
with them too.
"""

import importlib.util
import re
from collections.abc import Callable, Iterator, KeysView, Mapping, Set
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path


def _load_loads() -> Callable[[str], object]:
    """`loads` of the hooks' `hook_support.py`, loaded by path: bench is not a package and does
    not import coven. It is `json.loads` with a depth limit, so a line nested too deep is a
    ValueError on every Python and not a RecursionError that ends the report."""
    path = Path(__file__).resolve().parents[1] / "hooks" / "hook_support.py"
    spec = importlib.util.spec_from_file_location("coven_bench_usage_hook_support", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"bench: cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    loads: Callable[[str], object] = module.loads
    return loads


_loads = _load_loads()

ROLES = (
    "gm",
    "pm",
    "explorer",
    "implementer",
    "reviewer",
    "final-reviewer",
    "general-purpose",
    "other",
)
AGENT_PREFIX = "coven:"
ROLE_ALIASES = {"project-manager": "pm"}
SUBAGENTS_FOLDER = "subagents"
# The fields of a tool's input that the report classifies, per tool.
TEXT_FIELDS = {
    "SendMessage": ("message",),
    "Bash": ("command",),
    "Read": ("file_path",),
    "Grep": ("path", "pattern"),
    "Glob": ("path", "pattern"),
}
RECOMMENDED = "recom"
MANAGER_COMMAND = "coven pm "
# What a failed result starts with when a hook refused the call: the words in Claude Code's hooks
# reference, or the prefix of coven's own hooks. A refusal in other words is not seen, so the count
# is a lower bound.
REFUSAL = re.compile(r"\s*(?:PreToolUse:\S+ hook error\b|coven [a-z-]+: )")
INTERRUPTED = "[Request interrupted by user"
# The model of a message that Claude Code wrote itself (an API error, a resumed session).
ENGINE_MODEL = "<synthetic>"
# The stop reasons of a message that ends its turn.
TURN_ENDS = ("end_turn", "stop_sequence")
THINKING = ("thinking", "redacted_thinking")


@dataclass(frozen=True)
class Dialog:
    recommended: bool
    answered: bool
    took_recommendation: bool


@dataclass(frozen=True)
class Message:
    id: str
    at: datetime
    model: str
    usage: Mapping[str, object]


@dataclass(frozen=True)
class Call:
    tool: str
    at: datetime
    ended: datetime | None
    failed: bool
    text: str
    dialogs: tuple[Dialog, ...]
    refused: bool = False  # by a hook: the call never ran


@dataclass(frozen=True)
class Timeline:
    """When a session's file has records, without the history that a resumed session copies."""

    first: datetime
    last: datetime
    days: frozenset[date]  # in UTC, each day with a record
    # From a prompt or a tool result to the end of the message that answers it.
    model: tuple[tuple[datetime, datetime], ...]
    # From the end of a turn to the prompt that starts the next one; to the first record after the
    # end when no prompt does.
    between_turns: tuple[tuple[datetime, datetime], ...]
    # From a call that never got a result to the message or the prompt that follows it.
    no_result: tuple[tuple[datetime, datetime], ...]
    ends_in_call: bool  # no result, message or prompt follows the last call


@dataclass(frozen=True)
class Session:
    role: str
    messages: tuple[Message, ...]
    calls: tuple[Call, ...]
    unread_lines: int
    timeline: Timeline | None = None  # None: no record of its own with a time


@dataclass(frozen=True)
class _Question:
    text: str
    recommended: bool


def as_object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def blocks(content: object) -> Iterator[dict[str, object]]:
    if isinstance(content, list):
        yield from (block for block in content if isinstance(block, dict))


def read_record(line: str) -> dict[str, object] | None:
    """The JSON object of `line`; None when it is torn, broken, too deep or not an object."""
    try:
        record = _loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def timestamp(value: object) -> datetime | None:
    """The moment `value` names, in UTC when it names no zone; None when it names none."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
        moment = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
        moment.astimezone(UTC)
    except (ValueError, OverflowError):  # the second: no day of the calendar in UTC
        return None
    return moment


def _role(name: str) -> str:
    name = name.removeprefix(AGENT_PREFIX)
    name = ROLE_ALIASES.get(name, name)
    return name if name in ROLES else "other"


def _call_text(tool: str, tool_input: Mapping[str, object]) -> str:
    fields = (tool_input.get(field) for field in TEXT_FIELDS.get(tool, ()))
    return " ".join(value for value in fields if isinstance(value, str) and value)


def _questions(tool_input: Mapping[str, object]) -> tuple[_Question, ...]:
    asked = tool_input.get("questions")
    if not isinstance(asked, list):
        return ()
    questions = []
    for item in asked:
        question = as_object(item)
        text = question.get("question")
        options = question.get("options")
        labels = (
            (as_object(option).get("label") for option in options)
            if isinstance(options, list)
            else ()
        )
        recommended = any(
            isinstance(label, str) and RECOMMENDED in label.lower() for label in labels
        )
        questions.append(_Question(text if isinstance(text, str) else "", recommended))
    return tuple(questions)


def _dialog(question: _Question, answers: Mapping[str, object]) -> Dialog:
    answer = answers.get(question.text)
    took = isinstance(answer, str) and RECOMMENDED in answer.lower()
    return Dialog(question.recommended, answer is not None, question.recommended and took)


def _runs_manager(tool: str, tool_input: Mapping[str, object], text: str) -> bool:
    if tool == "Skill":
        skill = tool_input.get("skill")
        return isinstance(skill, str) and skill.endswith("manager")
    return tool == "Bash" and MANAGER_COMMAND in text


def _first_text(content: object) -> str:
    """The text of a message or a tool result: a string, or its first text block."""
    if isinstance(content, str):
        return content
    texts = (block.get("text") for block in blocks(content))
    return next((text for text in texts if isinstance(text, str)), "")


def _ends_turn(message: Mapping[str, object]) -> bool | None:
    """Whether a line of a message says that its turn ends here; None when it does not say."""
    reason = message.get("stop_reason")
    if reason is not None:
        return reason in TURN_ENDS
    types = [block.get("type") for block in blocks(message.get("content"))]
    return False if types and all(kind in THINKING for kind in types) else None


class _Turn:
    """When the turn ended, as far as the file shows it clearly: with a message of the model that
    makes no call, in a turn where every call has its result."""

    def __init__(self, *, message_calls: bool = False) -> None:
        self.ended: datetime | None = None
        self.ended_by_word = False  # the message itself says so
        self.noted: datetime | None = None  # the first record after the end
        self.message_calls = message_calls
        self._all_answered = True

    def message(self, at: datetime, *, ends: bool | None, is_new: bool) -> None:
        self.message_calls = self.message_calls and not is_new
        clear = ends is not False and self._all_answered and not self.message_calls
        self.ended = at if clear else None
        self.ended_by_word = clear and ends is True
        self.noted = None

    def note(self, at: datetime) -> None:
        if self.ended is not None and self.noted is None:
            self.noted = at

    def call(self) -> None:
        self.message_calls = True
        self.ended = None

    def unanswered_call(self) -> None:
        self._all_answered = False

    def lost_track(self) -> None:
        self.ended = None


class _Clock:
    """Builds a `Timeline` from the records of one file, in the file's order.

    A span of the model is kept only when its start is known: an interruption, a line that cannot
    be read or a call whose result is missing leaves the time before the next message out.
    """

    def __init__(self) -> None:
        self._forget()
        self._after_history = False

    def _forget(self) -> None:
        self._first: datetime | None = None
        self._last: datetime | None = None
        self._days: set[date] = set()
        self._model: list[tuple[datetime, datetime]] = []
        self._message_id: str | None = None
        self._asked: datetime | None = None
        self._open_calls: dict[str, datetime] = {}
        self._no_result: list[tuple[datetime, datetime]] = []
        self._between_turns: list[tuple[datetime, datetime]] = []
        self._turn = _Turn()

    def copied_message(self) -> None:
        """A message of an earlier file: what came before it in this file is a copy too."""
        self._forget()
        self._after_history = True

    def record(self, at: datetime) -> None:
        if self._after_history:
            return  # may still be a copy; the next prompt or new message is not
        self._first = at if self._first is None else min(self._first, at)
        self._last = at if self._last is None else max(self._last, at)
        self._days.add(at.astimezone(UTC).date())

    def note(self, at: datetime) -> None:
        """A record that is no message, prompt or result."""
        self.record(at)
        self._turn.note(at)

    def prompt(self, at: datetime) -> None:
        self._after_history = False
        self.record(at)
        self._asked = at
        self._drop_open_calls(at)
        self._next_turn(at)

    def interrupted(self, at: datetime) -> None:
        self.record(at)
        self.lost_track()
        self._drop_open_calls(at)

    def result(self, call_id: object, at: datetime) -> None:
        self.record(at)
        if isinstance(call_id, str):
            self._open_calls.pop(call_id, None)
        self._turn.lost_track()
        self._asked = None if self._after_history or self._open_calls else at

    def message(
        self, message_id: str, at: datetime, *, by_model: bool, ends_turn: bool | None
    ) -> None:
        self._after_history = False
        self.record(at)
        is_new = message_id != self._message_id
        if is_new:
            if self._turn.ended_by_word and by_model:
                # No prompt says when the model began: it may write from the first record on.
                self._next_turn(self._turn.noted)
            self._message_id = message_id
            asked = at if self._asked is None else min(self._asked, at)
            self._model.append((asked if by_model else at, at))
            self._asked = None
            if self._open_calls:
                self._turn.unanswered_call()
            self._drop_open_calls(at)
        elif by_model:
            start, end = self._model[-1]
            self._model[-1] = (start, max(end, at))
            if self._between_turns and self._between_turns[-1][0] == end:
                self._between_turns.pop()  # a prompt came while the model still wrote
        if by_model:
            self._turn.message(at, ends=ends_turn, is_new=is_new)
        else:
            self._turn.lost_track()

    def call(self, call_id: str, at: datetime) -> None:
        self._open_calls[call_id] = at
        self._turn.call()
        self._asked = None  # the message goes on after an earlier result: this call is open now

    def lost_track(self) -> None:
        self._asked = None
        self._turn.lost_track()

    def _next_turn(self, idle_until: datetime | None) -> None:
        if self._turn.ended is not None and idle_until is not None:
            self._between_turns.append((self._turn.ended, idle_until))
        # The last message may still go on after a prompt that came while it was written.
        self._turn = _Turn(message_calls=self._turn.message_calls)

    def _unanswered(self, at: datetime) -> tuple[tuple[datetime, datetime], ...]:
        return ((min(self._open_calls.values()), at),) if self._open_calls else ()

    def _drop_open_calls(self, at: datetime) -> None:
        self._no_result += self._unanswered(at)
        self._open_calls.clear()

    def timeline(self) -> Timeline | None:
        if self._first is None or self._last is None:
            return None
        return Timeline(
            self._first,
            self._last,
            frozenset(self._days),
            tuple(span for span in self._model if span[0] < span[1]),
            tuple(self._between_turns),
            (*self._no_result, *self._unanswered(self._last)),
            bool(self._open_calls),
        )


class _Transcript:
    """What one file adds up to. Lines go in one at a time; `session` reads the result."""

    def __init__(self, earlier_ids: Set[str]) -> None:
        self._earlier_ids = earlier_ids
        self._messages: dict[str, Message] = {}
        self._calls: dict[str, Call] = {}
        self._questions: dict[str, tuple[_Question, ...]] = {}
        self._unread_lines = 0
        self._clock = _Clock()
        self.agent_setting: str | None = None
        self.runs_manager = False

    @property
    def message_ids(self) -> KeysView[str]:
        return self._messages.keys()

    def add_line(self, line: str) -> None:
        if not line.strip():
            return
        record = read_record(line)
        if record is None:
            self.add_unread_line()
            return
        match record.get("type"):
            case "assistant":
                self._add_assistant(record)
            case "user":
                self._add_user(record)
            case "agent-setting":
                setting = record.get("agentSetting")
                self.agent_setting = setting if isinstance(setting, str) else ""
                self._add_other(record)
            case _:
                self._add_other(record)

    def add_unread_line(self) -> None:
        self._unread_lines += 1
        self._clock.lost_track()

    def session(self, role: str) -> Session:
        return Session(
            role,
            tuple(self._messages.values()),
            tuple(self._calls.values()),
            self._unread_lines,
            self._clock.timeline(),
        )

    def _add_other(self, record: Mapping[str, object]) -> None:
        """A line of another type: only its time is kept."""
        at = timestamp(record.get("timestamp"))
        if at is not None:
            self._clock.note(at)

    def _add_assistant(self, record: Mapping[str, object]) -> None:
        at = timestamp(record.get("timestamp"))
        message = as_object(record.get("message"))
        message_id, usage = message.get("id"), message.get("usage")
        if at is None or not isinstance(message_id, str) or not isinstance(usage, dict):
            self.add_unread_line()
            return
        if message_id in self._earlier_ids:
            self._clock.copied_message()
            return
        model = message.get("model")
        by_model = model != ENGINE_MODEL
        self._clock.message(message_id, at, by_model=by_model, ends_turn=_ends_turn(message))
        known = self._messages.get(message_id)
        self._messages[message_id] = (
            Message(message_id, at, model if isinstance(model, str) else "", usage)
            if known is None
            else replace(known, usage=usage)
        )
        for block in blocks(message.get("content")):
            if block.get("type") == "tool_use":
                self._add_call(block, at)

    def _add_call(self, block: Mapping[str, object], at: datetime) -> None:
        call_id, tool = block.get("id"), block.get("name")
        if not isinstance(call_id, str) or not isinstance(tool, str) or call_id in self._calls:
            return
        tool_input = as_object(block.get("input"))
        text = _call_text(tool, tool_input)
        questions = _questions(tool_input) if tool == "AskUserQuestion" else ()
        dialogs = tuple(_dialog(question, {}) for question in questions)
        self._calls[call_id] = Call(tool, at, None, False, text, dialogs)
        self._clock.call(call_id, at)
        if questions:
            self._questions[call_id] = questions
        self.runs_manager = self.runs_manager or _runs_manager(tool, tool_input, text)

    def _add_user(self, record: Mapping[str, object]) -> None:
        at = timestamp(record.get("timestamp"))
        content = as_object(record.get("message")).get("content")
        results = [block for block in blocks(content) if block.get("type") == "tool_result"]
        if at is None:
            # Without a time the result cannot end its call: that is a line lost, not a line of no use.
            if results:
                self.add_unread_line()
            return
        if not results:
            self._add_prompt(at, content, is_meta=record.get("isMeta") is True)
            return
        answers = as_object(as_object(record.get("toolUseResult")).get("answers"))
        for block in results:
            self._close_call(block, at, answers)
            self._clock.result(block.get("tool_use_id"), at)

    def _add_prompt(self, at: datetime, content: object, *, is_meta: bool) -> None:
        if _first_text(content).startswith(INTERRUPTED):
            self._clock.interrupted(at)
        elif is_meta:
            self._clock.note(at)  # of Claude Code, not a prompt
        else:
            self._clock.prompt(at)

    def _close_call(
        self, result: Mapping[str, object], at: datetime, answers: Mapping[str, object]
    ) -> None:
        call_id = result.get("tool_use_id")
        if not isinstance(call_id, str) or call_id not in self._calls:
            return
        call = self._calls[call_id]
        questions = self._questions.pop(call_id, ())
        dialogs = tuple(_dialog(question, answers) for question in questions) or call.dialogs
        failed = result.get("is_error") is True
        refused = failed and REFUSAL.match(_first_text(result.get("content"))) is not None
        self._calls[call_id] = replace(
            call, ended=at, failed=failed, dialogs=dialogs, refused=refused
        )


def _lines(path: Path) -> Iterator[str]:
    # Invalid bytes become replacement characters: that line fails as JSON, the rest still reads.
    with path.open(encoding="utf-8", errors="replace") as lines:
        yield from lines


def _first_timestamp(path: Path) -> datetime | None:
    try:
        for line in _lines(path):
            record = read_record(line)
            moment = timestamp(record.get("timestamp")) if record else None
            if moment is not None:
                return moment
    except OSError:
        pass  # `read_sessions` meets the same error on this file and counts it
    return None


def _reading_order(projects: Path) -> list[Path]:
    """Every transcript, the one that started first first; a file with no timestamp is last."""
    last = datetime.max.replace(tzinfo=UTC)
    started = {path: _first_timestamp(path) for path in projects.rglob("*.jsonl")}
    return sorted(started, key=lambda path: (started[path] or last, str(path)))


def _is_subagent(path: Path, projects: Path) -> bool:
    return SUBAGENTS_FOLDER in path.relative_to(projects).parts[:-1]


def _subagent_role(path: Path, transcript: _Transcript) -> str:
    meta = path.with_name(f"{path.stem}.meta.json")
    try:
        agent_type = as_object(_loads(meta.read_text(encoding="utf-8"))).get("agentType")
    except (FileNotFoundError, ValueError):
        return "other"
    except OSError:
        transcript.add_unread_line()
        return "other"
    return _role(agent_type) if isinstance(agent_type, str) else "other"


def _main_role(transcript: _Transcript) -> str:
    if transcript.agent_setting is not None:
        return _role(transcript.agent_setting)
    return "gm" if transcript.runs_manager else "other"


def read_sessions(projects: Path) -> Iterator[Session]:
    """One session per transcript file under `projects`, in the order the files started.

    A message id met in an earlier file belongs to that file: the later file drops it, with its
    calls, so a resumed session does not count its history twice. A file or `.meta.json` that
    cannot be read (no permission, a folder of that name) is cut there and counts as one unread
    line of its session.
    """
    earlier_ids: set[str] = set()
    for path in _reading_order(projects):
        transcript = _Transcript(earlier_ids)
        try:
            for line in _lines(path):
                transcript.add_line(line)
        except OSError:
            transcript.add_unread_line()  # the file is cut here; the lines before it stay
        earlier_ids.update(transcript.message_ids)
        if _is_subagent(path, projects):
            role = _subagent_role(path, transcript)
        else:
            role = _main_role(transcript)
        yield transcript.session(role)
