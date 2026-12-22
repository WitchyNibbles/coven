"""What the transcripts of a run say: what it cost, what can still be in flight, and who did what.

The agent owns the home the transcripts lie in. So nothing there is followed or waited for: the
transcripts are copied first, regular files only, and read from the copy. What a session does not
write itself, such as a link or a pipe in their place, is reported, and the run ends on it.

`bench/`'s reader gives the sessions, their roles, messages and usage, one per message id, and its
price table the cost. What that reader drops is scanned here: how a response stopped, the Agent
calls, their answers and the task notifications.
"""

from __future__ import annotations

import math
import os
import shutil
import stat
import tempfile
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from bench_readers import Message, Session, context_tokens, message_cost, read_sessions

from coven import safe_json
from pilot.ledger import ROOT_PREFIX

SYNTHETIC: Final = "<synthetic>"  # a message Claude Code writes itself: no model, no cost
OUTPUT_BOUND: Final = 32_000  # the most tokens one response may have, as the box is told
OPUS: Final = "claude-opus-4-8"  # the dearest Opus, for a model not known yet
PROJECTS: Final = (".claude", "projects")
AGENT_PREFIX: Final = "agent-"
AGENT_TOOLS: Final = ("Agent", "Task")
LIMIT_REFUSAL: Final = "Concurrent subagent limit reached"
NOTIFICATION: Final = "<task-notification>"
REVIEW_ROLES: Final = ("reviewer", "final-reviewer")
SUBAGENTS_FOLDER: Final = "subagents"
WRITTEN: Final = (".jsonl", ".meta.json")  # the files of a session
MAX_DEPTH: Final = 8  # of folders under projects/; a session makes four
NEVER: Final = datetime.min.replace(tzinfo=UTC)


# The copy


def _open_folder(base: Path, parts: Sequence[str]) -> int:
    """A descriptor of `base/parts`, none of `parts` being a link."""
    descriptor = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
    for part in parts:
        try:
            below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
        finally:
            os.close(descriptor)
        descriptor = below
    return descriptor


def _copy_file(folder: int, name: str, target: Path) -> bool:
    """Copies the regular file `name` of the open `folder` to `target`; False for anything else."""
    try:
        # Non-blocking: opening a pipe must not wait for a writer.
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:  # renamed away since it was listed
        return True
    except OSError:
        return False
    with os.fdopen(descriptor, "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as copy:
            shutil.copyfileobj(source, copy)
    return True


def _is_link(folder: int, name: str) -> bool:
    try:
        return stat.S_ISLNK(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except FileNotFoundError:  # gone since it was listed
        return False


def _copy_tree(folder: int, target: Path) -> bool:
    unclean: list[str] = []

    def failed(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):  # gone since it was listed
            unclean.append(str(error))

    for here, folders, files, at in os.fwalk(".", dir_fd=folder, onerror=failed):
        if any(_is_link(at, name) for name in folders):
            unclean.append("a linked folder")
        if folders and len(Path(here).parts) >= MAX_DEPTH:
            unclean.append("folders deeper than a session makes")
            folders.clear()
        for name in files:
            if name.endswith(WRITTEN) and not _copy_file(at, name, target / here / name):
                unclean.append("not a file a session writes")
    return not unclean


def copy_transcripts(home: Path, target: Path, *, below: Sequence[str] = ()) -> bool:
    """Copies the transcripts of the home at `home`, or at the folders `below` it, to `target`.
    False when something in their place is not what a session writes; the rest is copied all the
    same. No link is followed from `home` on."""
    try:
        folder = _open_folder(home.parent, (home.name, *below, *PROJECTS))
    except FileNotFoundError:  # no session has written yet
        return True
    except OSError:
        return False
    try:
        return _copy_tree(folder, target)
    except OSError:
        return False
    finally:
        os.close(folder)


# The scan


@dataclass
class _File:
    """What one transcript adds to the figures of `bench/`'s reader."""

    agent: str  # the agent's id; "" for the PM's own
    call: str = ""  # the Agent call that started the agent
    started: datetime = NEVER
    at: datetime = NEVER  # its last message
    ended: bool = False  # that message is a response that ended its turn
    first_id: str = ""  # of its responses with a price
    last_id: str = ""
    texts: dict[str, str] = field(default_factory=dict)  # message id -> its text so far
    text: str = ""  # the last text


@dataclass
class _Scan:
    files: list[_File] = field(default_factory=list)
    calls: set[str] = field(default_factory=set)  # the Agent calls
    answered: set[str] = field(default_factory=set)  # every call with an answer
    launched: dict[str, str] = field(default_factory=dict)  # agent id -> its model
    held: dict[str, datetime] = field(default_factory=dict)  # agent id -> when the result came
    refused: set[str] = field(default_factory=set)  # calls over the subagent limit
    uncounted: bool = False  # a response that `bench/`'s reader drops, so that it costs nothing


def as_object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _string(value: object) -> str:
    return value if isinstance(value, str) else ""


def blocks(content: object) -> Iterator[dict[str, object]]:
    if isinstance(content, list):
        yield from (block for block in content if isinstance(block, dict))


def records(text: bytes) -> Iterator[dict[str, object]]:
    """The JSON objects of `text`, one per line; a torn or broken line is left out."""
    for line in text.split(b"\n"):
        try:
            record = safe_json.loads(line.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record


def _time(value: object) -> datetime:
    try:
        moment = datetime.fromisoformat(_string(value))
    except ValueError:
        return NEVER
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _response(scan: _Scan, file: _File, message: Mapping[str, object]) -> None:
    message_id = _string(message.get("id"))
    file.ended = message.get("stop_reason") == "end_turn"
    if message.get("model") != SYNTHETIC and message_id:
        file.first_id = file.first_id or message_id
        file.last_id = message_id
    for block in blocks(message.get("content")):
        if block.get("type") == "text":
            file.texts[message_id] = file.texts.get(message_id, "") + _string(block.get("text"))
            file.text = file.texts[message_id]
        elif block.get("type") == "tool_use" and block.get("name") in AGENT_TOOLS:
            scan.calls.add(_string(block.get("id")))


def _countable(message: Mapping[str, object], at: datetime) -> bool:
    if message.get("model") == SYNTHETIC:
        return True
    named = bool(_string(message.get("id"))) and isinstance(message.get("usage"), dict)
    return named and at != NEVER


def _notified(scan: _Scan, words: str, at: datetime) -> None:
    """A task notification hands an agent's result to its parent."""
    if not words.startswith(NOTIFICATION):
        return
    head = words.partition("<result>")[0]
    agent = head.partition("<task-id>")[2].partition("</task-id>")[0]
    if agent and "<status>" in head:  # without one it is news of a task, not its end
        scan.held[agent] = max(at, scan.held.get(agent, NEVER))


def _answers(scan: _Scan, record: Mapping[str, object], at: datetime) -> None:
    content = as_object(record.get("message")).get("content")
    _notified(scan, _string(content), at)
    for block in blocks(content):
        if block.get("type") != "tool_result":
            continue
        call = _string(block.get("tool_use_id"))
        scan.answered.add(call)
        if block.get("is_error") is True and LIMIT_REFUSAL in str(block.get("content")):
            scan.refused.add(call)
    result = as_object(record.get("toolUseResult"))
    agent = _string(result.get("agentId"))
    if agent and result.get("status") == "async_launched":
        scan.launched[agent] = _string(result.get("resolvedModel"))
    elif agent and result.get("status") == "completed":
        scan.held[agent] = max(at, scan.held.get(agent, NEVER))


def _scan_record(scan: _Scan, file: _File, record: Mapping[str, object]) -> None:
    at = _time(record.get("timestamp"))
    file.started = file.started if file.started != NEVER else at
    match record.get("type"):
        case "assistant":
            file.at = at
            message = as_object(record.get("message"))
            scan.uncounted = scan.uncounted or not _countable(message, at)
            _response(scan, file, message)
        case "user":
            file.at, file.ended = at, False
            _answers(scan, record, at)
        case "attachment":
            attachment = as_object(record.get("attachment"))
            if attachment.get("type") == "queued_command":  # input that waits for a response
                file.at, file.ended = at, False
                _notified(scan, _string(attachment.get("prompt")), at)
        case _:
            pass  # holds neither a message nor what one waits for


def _file_of(path: Path, projects: Path) -> _File:
    if SUBAGENTS_FOLDER not in path.relative_to(projects).parts[:-1]:
        return _File(agent="")
    file = _File(agent=path.stem.removeprefix(AGENT_PREFIX))
    try:
        meta = safe_json.loads(path.with_name(f"{path.stem}.meta.json").read_text("utf-8"))
    except (OSError, ValueError):
        return file
    file.call = _string(as_object(meta).get("toolUseId"))
    return file


def _scan(folder: Path) -> _Scan:
    scan = _Scan()
    for path in sorted(path for path in folder.rglob("*.jsonl") if path.is_file()):
        file = _file_of(path, folder)
        for record in records(path.read_bytes()):
            _scan_record(scan, file, record)
        scan.files.append(file)
    scan.files.sort(key=lambda file: file.started)
    return scan


# The figures


def _cost(model: str, usage: Mapping[str, object]) -> float | None:
    """The price table's cost; None also for counts that give no amount of money."""
    try:
        cost = message_cost(model, usage)
    except OverflowError:
        return None
    return cost if cost is not None and 0 <= cost < math.inf else None


def _estimate(model: str, context: int) -> float:
    """What one more response can cost: the whole context written to the cache again for an
    hour, and as much output as a response may have."""
    usage = {
        "cache_creation_input_tokens": context,
        "cache_creation": {"ephemeral_1h_input_tokens": context},
        "output_tokens": OUTPUT_BOUND,
    }
    cost = _cost(model, usage)
    if cost is None:
        cost = _cost(OPUS, usage)
    return math.inf if cost is None else cost  # no price at all: the run cannot go on


def _is_open(scan: _Scan, file: _File) -> bool:
    """A session is open until its last message ends its turn or its parent holds its result,
    one that came after that message."""
    result = scan.held.get(file.agent)
    return not file.ended and (result is None or result < file.at)


def _in_flight(scan: _Scan, messages: Mapping[str, Message]) -> float:
    def context_of(message_id: str) -> int:
        message = messages.get(message_id)
        return 0 if message is None else context_tokens(message.usage)

    first = next((context_of(file.first_id) for file in scan.files if not file.agent), 0)
    total = 0.0
    for file in scan.files:
        if not _is_open(scan, file):
            continue
        if message := messages.get(file.last_id):
            total += _estimate(message.model, context_of(file.last_id))
        elif file.agent:  # no response yet
            total += _estimate(scan.launched.get(file.agent, ""), first)
    seen = {file.agent for file in scan.files} | scan.held.keys()
    total += sum(
        _estimate(model, first) for agent, model in scan.launched.items() if agent not in seen
    )
    waited_for = scan.calls - scan.answered - {file.call for file in scan.files}
    return total + sum(_estimate("", first) for _ in waited_for)


@dataclass(frozen=True)
class Reading:
    """The transcripts of a home at one moment."""

    clean: bool  # everything in their place is what a session writes
    measured: float | None  # None: a message that cannot be priced
    in_flight: float
    cost_by_role: Mapping[str, float]
    models: Mapping[str, Mapping[str, int]]  # role -> model -> sessions that used it
    reviews: tuple[str, ...]  # the last text of each reviewer and final reviewer
    refused_agents: int


def _priced(message: Message) -> float | None:
    return 0.0 if message.model == SYNTHETIC else _cost(message.model, message.usage)


def _costs(sessions: Sequence[Session]) -> tuple[float | None, dict[str, float]]:
    """The cost of every message, and per role that of those with a price."""
    by_role: dict[str, float] = {}
    unpriced = False
    for session in sessions:
        for message in session.messages:
            cost = _priced(message)
            unpriced = unpriced or cost is None
            by_role[session.role] = by_role.get(session.role, 0.0) + (cost or 0.0)
    return None if unpriced else sum(by_role.values()), by_role


def _models(sessions: Sequence[Session]) -> dict[str, dict[str, int]]:
    used: dict[str, Counter[str]] = {}
    for session in sessions:
        models = {message.model for message in session.messages} - {SYNTHETIC}
        if models:
            used.setdefault(session.role, Counter()).update(models)
    return {role: dict(models) for role, models in used.items()}


def _reading(folder: Path, *, clean: bool) -> Reading:
    sessions = list(read_sessions(folder))
    scan = _scan(folder)
    messages = {message.id: message for session in sessions for message in session.messages}
    roles = {message.id: session.role for session in sessions for message in session.messages}
    measured, by_role = _costs(sessions)
    return Reading(
        clean=clean,
        measured=None if scan.uncounted else measured,
        in_flight=_in_flight(scan, messages),
        cost_by_role=by_role,
        models=_models(sessions),
        reviews=tuple(
            file.text
            for file in scan.files
            if file.text and roles.get(file.last_id) in REVIEW_ROLES
        ),
        refused_agents=len(scan.refused),
    )


def read_home(home: Path, *, scratch: Path | None = None) -> Reading:
    """The transcripts of the home at `home`, or of the run whose root `home` is: a scratch folder
    by its name, with the home at `box/home`. Only a root is looked below: what an agent makes in
    its home must not stand for the run, since of one message id the oldest copy counts.

    The copy it reads is made in `scratch`, and in the root itself for a root, so that `recover`
    deletes what a killed harness leaves; with neither, in the temp folder."""
    below: tuple[str, ...] = ()
    if home.name.startswith(ROOT_PREFIX):
        below, scratch = ("box", "home"), home if home.is_dir() else scratch
    with tempfile.TemporaryDirectory(prefix="meter-", dir=scratch) as folder:
        mirror = Path(folder)
        return _reading(mirror, clean=copy_transcripts(home, mirror / "home", below=below))


def measured_cost(home: Path) -> float | None:
    """What the messages of the transcripts under `home` or under a run's root cost; None when
    one has no price or when no copy can be made to read. It takes whatever a dead run left
    there."""
    try:
        return read_home(home).measured
    except OSError:
        return None


def in_flight(home: Path) -> float:
    """What the open sessions under `home` can still cost before anyone sees it."""
    return read_home(home).in_flight
