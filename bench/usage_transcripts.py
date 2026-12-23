"""Local Claude Code transcripts as sessions: who ran, what each message used, what each call did.

A transcript is a file of JSON lines, one file per session. `read_sessions` streams every file
under a projects folder, one at a time, and keeps only what `Session` holds: tool inputs and
results are read, then dropped. A line that cannot be used is skipped and counted in
`Session.unread_lines`. The readers of one line's values are public: evals/ reads transcripts
with them too.
"""

import importlib.util
from collections.abc import Callable, Iterator, KeysView, Mapping, Set
from dataclasses import dataclass, replace
from datetime import UTC, datetime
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


@dataclass(frozen=True)
class Session:
    role: str
    messages: tuple[Message, ...]
    calls: tuple[Call, ...]
    unread_lines: int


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
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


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


class _Transcript:
    """What one file adds up to. Lines go in one at a time; `session` reads the result."""

    def __init__(self, earlier_ids: Set[str]) -> None:
        self._earlier_ids = earlier_ids
        self._messages: dict[str, Message] = {}
        self._calls: dict[str, Call] = {}
        self._questions: dict[str, tuple[_Question, ...]] = {}
        self._unread_lines = 0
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
            case _:
                pass  # a line of another type holds nothing the interface keeps

    def add_unread_line(self) -> None:
        self._unread_lines += 1

    def session(self, role: str) -> Session:
        return Session(
            role, tuple(self._messages.values()), tuple(self._calls.values()), self._unread_lines
        )

    def _add_assistant(self, record: Mapping[str, object]) -> None:
        at = timestamp(record.get("timestamp"))
        message = as_object(record.get("message"))
        message_id, usage = message.get("id"), message.get("usage")
        if at is None or not isinstance(message_id, str) or not isinstance(usage, dict):
            self.add_unread_line()
            return
        if message_id in self._earlier_ids:
            return
        model = message.get("model")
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
        if questions:
            self._questions[call_id] = questions
        self.runs_manager = self.runs_manager or _runs_manager(tool, tool_input, text)

    def _add_user(self, record: Mapping[str, object]) -> None:
        at = timestamp(record.get("timestamp"))
        results = [
            block
            for block in blocks(as_object(record.get("message")).get("content"))
            if block.get("type") == "tool_result"
        ]
        if at is None:
            # Without a time the result cannot end its call: that is a line lost, not a line of no use.
            if results:
                self.add_unread_line()
            return
        answers = as_object(as_object(record.get("toolUseResult")).get("answers"))
        for block in results:
            self._close_call(block, at, answers)

    def _close_call(
        self, result: Mapping[str, object], at: datetime, answers: Mapping[str, object]
    ) -> None:
        call_id = result.get("tool_use_id")
        if not isinstance(call_id, str) or call_id not in self._calls:
            return
        call = self._calls[call_id]
        questions = self._questions.pop(call_id, ())
        dialogs = tuple(_dialog(question, answers) for question in questions) or call.dialogs
        self._calls[call_id] = replace(
            call, ended=at, failed=result.get("is_error") is True, dialogs=dialogs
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
