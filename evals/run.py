"""Plays role cases in a throwaway home with a real `claude -p` session, and grades their events.

    uv run python evals/run.py [--suite roles|decisions] [--case GLOB] [--runs 3]
        [--max-cost-usd 10] [--timeout 900] [--model NAME] [--coven DIR] [--superpowers DIR]
        [--token-file FILE] [--keep]

Each run gets a temporary root of its own with a home, a work repo holding the case's files, a
memory store, and copies of coven and superpowers. The session's environment is only what it needs;
the token is in that environment and nowhere else. The runner reads the session's event stream as
it comes, stops the session at the first event the case says decides it, and grades the events.

A run that ends by itself costs what its session says. One that is stopped has no total: its cost is
summed from its messages, with the output counts of the transcripts the session wrote in its
throwaway home, and is a lower bound. When there is no transcript, or it holds none of the
stream's messages, the figure is far too low and no run starts after it. When only some lines cannot
be read, the runner warns.

A run is `pass` or `fail` by the case's checks, or `error` when the session did not give a result to
grade: a login failure, a crash, the time limit, no start, a session cut off before a result of
subtype `success`, or no cost figure at all. A run with no cost figure ends the spending: the limit
cannot be kept without it, so no run starts after it (they count as `not run`).

Exit status: 0 when every planned run happened without an error (a failing case is a result), 1 when
a run had an error or was left out, 2 for bad arguments, no token, or a token file that others can
read.
"""

import argparse
import contextlib
import importlib.util
import json
import math
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from itertools import product
from pathlib import Path
from types import FrameType, ModuleType
from typing import IO, NoReturn, Protocol

from eval_cases import (
    Case,
    CaseError,
    Event,
    Kind,
    Role,
    decides,
    failures,
    load_cases,
    tool_event,
)

from coven import paths, safe_json
from coven.proc import (
    PARENT_SIGNALS,
    read_back,
    run_reaped,
    signals_end_group,
    start_group,
    stop_group,
)

REPO = Path(__file__).resolve().parents[1]
CASES = Path(__file__).resolve().parent / "cases"
DECISION_CASES = CASES.with_name("decision-cases")
RESULTS = Path(__file__).resolve().parent / "results"

LOGIN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
ROLE_VARIABLE = "COVEN_SESSION_ROLE"
TEMPORARY_VARIABLE = "CLAUDE_CODE_TMPDIR"
TEMPORARY_FOLDER = "tmp"  # under the throwaway root, so it goes with it
PM_AGENT = "coven:project-manager"
MASKED = "[token]"
# The session gets this long to end its own children after the TERM; the KILL follows.
STOP_GRACE = 10.0
GIT_TIMEOUT = 30.0
READ_BYTES = 65536
REASON_LIMIT = 200
# No `printenv *`: the session's environment holds the token.
TOOL_RULES = (
    "Bash(printenv COVEN_SESSION_ROLE)",
    "Bash(git status *)",
    "Bash(git log *)",
    "Bash(git diff *)",
    "Bash(git worktree add *)",
    "Bash(ls *)",
    "Bash(coven memory search *)",
    "Skill",
)
EMPTY_STORE = ("user", "systems", "projects")
# What `coven memory init` writes, and `is_store` asks for. Not imported: --coven can name another
# coven than the one that runs this file, and the session's store is made for that one.
STORE_ATTRIBUTES = (".gitattributes", "INDEX.md merge=union\n")
GIT_OPTIONS = (
    "-c",
    "init.defaultBranch=main",
    "-c",
    "user.name=Sam Rivera",
    "-c",
    "user.email=sam.rivera@example.invalid",
    "-c",
    "commit.gpgsign=false",
)
# Left out of coven's copy: a role that lists the plugin folder would find its own cases and the
# cases' good and bad wordings there, and in the specs, the plans and the decision suite's document
# their pass criteria. The rest of tests/ stays: an installed coven has it too.
NOT_COPIED = (
    "evals/",
    "bench/",
    "tests/evals/",
    "docs/specs/",
    "docs/plans/",
    "docs/decision-memory-evals.md",
)
GROUP_AND_OTHERS = 0o077
VERSION = re.compile(r"\d+(\.\d+)*")
TRANSCRIPTS = Path(".claude", "projects")  # under the session's HOME
AT_LEAST = ">="  # before a cost that is a lower bound
LOWER_BOUND_NOTE = (
    f"{AT_LEAST} is a lower bound, not a total: the session gave no total of its own, and of a response\n"
    "still being written when it ended, the output is not counted. A few finished responses\n"
    "may be undercounted too.\n"
)


class _Message(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def model(self) -> str: ...
    @property
    def usage(self) -> Mapping[str, object]: ...


class _Session(Protocol):
    @property
    def messages(self) -> Sequence[_Message]: ...
    @property
    def unread_lines(self) -> int: ...


def _load_bench(name: str) -> ModuleType:
    """`bench/<name>.py`, loaded by path: bench is not a package."""
    path = REPO / "bench" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"coven_eval_{name}", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"run.py: cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_prices = _load_bench("prices")
message_cost: Callable[[str, Mapping[str, object]], float | None] = _prices.message_cost
context_tokens: Callable[[Mapping[str, object]], int] = _prices.context_tokens
read_sessions: Callable[[Path], Iterator[_Session]] = _load_bench("usage_transcripts").read_sessions


class Status(StrEnum):
    PASSED = "pass"
    FAILED = "fail"
    ERRORED = "error"


class Gap(StrEnum):
    """Why a summed cost may miss far more than a lower bound usually does."""

    NO_TRANSCRIPT = "no transcript of the session was found"
    NONE_HELD = "the transcripts hold none of the messages the stream showed"
    UNREAD = "some transcript lines could not be read"

    @property
    def far_too_low(self) -> bool:
        """Whether the figure is no figure to spend on, rather than one that may be too low."""
        return self is not Gap.UNREAD

    @property
    def effect(self) -> str:
        if self.far_too_low:
            return (
                "the cost is far too low, --max-cost-usd cannot be kept and no run starts after it"
            )
        return "the cost may be too low and --max-cost-usd may not be held"


@dataclass(frozen=True)
class Setup:
    """What a run needs besides its case: the plugins, the token, and its limits."""

    coven: Path
    superpowers: Path
    token: str = field(repr=False)  # a traceback must not print it
    model: str | None = None
    timeout: float = 900.0
    budget_usd: float = 10.0


@dataclass(frozen=True)
class Outcome:
    """How a run ended. `cost_usd` is None when no figure could be had; `lower_bound` says the
    figure is the sum of the messages seen, not the session's own total; `cost_gap` says why that
    sum is not to be relied on for the spending limit."""

    status: Status
    reasons: tuple[str, ...]
    cost_usd: float | None
    events: tuple[Event, ...]
    lower_bound: bool = False
    cost_gap: Gap | None = None


class SetupError(Exception):
    """A run cannot be set up: the message says what is wrong, for stderr."""


class TimeLimitError(Exception):
    """The run took longer than its time limit."""


# The stream


@dataclass
class _Tally:
    """What the stream has shown so far."""

    events: list[Event] = field(default_factory=list)
    # message id -> (model, the last usage seen): one message comes on several lines. The stream's
    # output count is a placeholder: the transcripts' figures replace it once the session is ended.
    usage: dict[str, tuple[str, Mapping[str, object]]] = field(default_factory=dict)
    result: Mapping[str, object] | None = None

    def take(self, line: bytes) -> list[Event]:
        """Fold one line in, and say which events it brought."""
        fields = _parse_object(line)
        match fields.get("type"):
            case "assistant":
                brought = self._assistant(fields)
            case "result":
                self.result = fields
                brought = _result_events(fields)
            case _:
                brought = []
        self.events.extend(brought)
        return brought

    @property
    def ended_well(self) -> bool:
        """Whether the session gave a proper end: a result of subtype `success` with no error."""
        result = self.result
        return (
            result is not None and result.get("subtype") == "success" and not result.get("is_error")
        )

    @property
    def error_text(self) -> str:
        """What a result that is not a proper end says: its `errors`, else its text."""
        if self.result is None or self.ended_well:
            return ""
        errors = self.result.get("errors")
        if isinstance(errors, list):
            flat = (" ".join(error.split()) for error in errors if isinstance(error, str))
            listed = "; ".join(error for error in flat if error)
            if listed:
                return listed
        return _text_of(self.result.get("result"))

    def _assistant(self, line: Mapping[str, object]) -> list[Event]:
        message = line.get("message")
        if not isinstance(message, dict):
            return []
        self._count(message)
        # A subagent's calls are its own: they cost, but the role is not graded on them.
        if line.get("parent_tool_use_id") is not None:
            return []
        blocks = message.get("content")
        calls = (_tool_event(block) for block in blocks) if isinstance(blocks, list) else ()
        return [event for event in calls if event is not None]

    def _count(self, message: Mapping[str, object]) -> None:
        message_id, model, usage = message.get("id"), message.get("model"), message.get("usage")
        if isinstance(message_id, str) and isinstance(model, str) and isinstance(usage, dict):
            self.usage[message_id] = (model, usage)


def _parse_object(line: bytes) -> Mapping[str, object]:
    try:
        parsed = safe_json.loads(line.decode("utf-8"))
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _text_of(value: object) -> str:
    return value if isinstance(value, str) else ""


def _tool_event(block: object) -> Event | None:
    if not isinstance(block, dict) or block.get("type") != "tool_use":
        return None
    name, given = block.get("name"), block.get("input")
    if not isinstance(name, str):
        return None
    return tool_event(name, given if isinstance(given, dict) else {})


def _result_events(line: Mapping[str, object]) -> list[Event]:
    """The result's text as a message, when the session came to a proper end."""
    if line.get("subtype") != "success" or line.get("is_error"):
        return []
    return [Event(Kind.MESSAGE, _text_of(line.get("result")))]


def _lines(descriptor: int, deadline: float) -> Generator[bytes, None, None]:
    """The lines read from `descriptor` as they come; TimeLimitError when `deadline` passes.

    The wait is on the descriptor with the time left, so a silent session is cut off too.
    """
    pending = b""
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not selector.select(timeout=left):
                raise TimeLimitError
            chunk = os.read(descriptor, READ_BYTES)
            if not chunk:
                break
            *complete, pending = (pending + chunk).split(b"\n")
            yield from complete
    if pending:
        yield pending


type _Usage = Mapping[str, tuple[str, Mapping[str, object]]]  # message id -> (model, usage)


@dataclass(frozen=True)
class _Transcripts:
    """What the session's transcripts add up to, its subagents' included."""

    usage: _Usage  # only the messages with an output count
    files: int
    unread_lines: int  # a torn last line is not one

    def gap(self, streamed: _Usage) -> Gap | None:
        """What says that the output counts did not all come from here."""
        used = {key for key, (_, usage) in streamed.items() if _used_tokens(usage)}
        if used and not self.files:
            return Gap.NO_TRANSCRIPT
        # One message alone may be the deciding one, not written yet when the session ended.
        if len(used) > 1 and used.isdisjoint(self.usage):
            return Gap.NONE_HELD
        return Gap.UNREAD if self.unread_lines else None


def _is_torn(path: Path) -> bool:
    """Whether the file's last line is cut off, as a session that is killed can leave it."""
    try:
        with path.open("rb") as file:
            file.seek(-1, os.SEEK_END)
            return file.read(1) != b"\n"
    except OSError:  # empty, or not to be opened: the reader counts what it cannot read
        return False


def _read_transcripts(home: Path) -> _Transcripts:
    """The transcripts under `home`. They hold the output count of a finished response, also of one
    the stream never showed."""
    folder = home / TRANSCRIPTS
    sessions = list(read_sessions(folder))
    usage = {
        message.id: (message.model, message.usage)
        for session in sessions
        for message in session.messages
        if isinstance(message.usage.get("output_tokens"), int)
    }
    unread = sum(session.unread_lines for session in sessions)
    torn = sum(_is_torn(path) for path in folder.rglob("*.jsonl"))
    return _Transcripts(usage, len(sessions), max(0, unread - torn))


def _used_tokens(usage: Mapping[str, object]) -> bool:
    return bool(context_tokens(usage) or usage.get("output_tokens"))


def _cost(tally: _Tally) -> tuple[float | None, bool]:
    """The cost and whether it is only a lower bound.

    The session's own total when its result line has one; else the sum over the messages seen,
    which a stopped run has less of than the whole. A result written after a crash can hold zeroed
    figures, so a total of zero beside messages that used tokens is not taken. A message without
    tokens (Claude Code writes such ones itself) costs nothing and needs no price. None when
    another message has no price.
    """
    total = None if tally.result is None else tally.result.get("total_cost_usd")
    used = [(model, usage) for model, usage in tally.usage.values() if _used_tokens(usage)]
    if isinstance(total, int | float) and not isinstance(total, bool) and (total or not used):
        return float(total), False
    dollars = 0.0
    for model, usage in used:
        price = message_cost(model, usage)
        if price is None:
            return None, True
        dollars += price
    return dollars, True


# The session


@dataclass(frozen=True)
class _Command:
    argv: list[str]
    env: dict[str, str]
    cwd: Path


@dataclass
class _Played:
    """What came of starting the session, before it is graded."""

    tally: _Tally
    stderr: str = ""
    problem: str = ""  # the reason the run is an error before any grading
    decided: bool = False


def _mask(text: str, token: str) -> str:
    """`text` without the token, also as JSON would write it; as it is when there is no token."""
    if not token:
        return text
    escaped = json.dumps(token, ensure_ascii=False)[1:-1]
    return text.replace(token, MASKED).replace(escaped, MASKED)


def _watch(case: Case, tally: _Tally, descriptor: int, timeout: float) -> tuple[str, bool]:
    """Reads events until one decides the case: (a problem, whether one decided)."""
    deadline = time.monotonic() + timeout
    try:
        with contextlib.closing(_lines(descriptor, deadline)) as lines:
            for line in lines:
                if any(decides(case, event) for event in tally.take(line)):
                    return "", True
    except TimeLimitError:
        return f"time limit of {timeout:g} s hit", False
    return "", False


def _launch(command: _Command, errors: IO[bytes]) -> tuple[subprocess.Popen[bytes], int]:
    """Starts the session in a group of its own with its stdout on a pipe: it and the read end."""
    read_end, write_end = os.pipe()
    try:
        process = start_group(
            command.argv, stdout=write_end, stderr=errors, cwd=command.cwd, env=command.env
        )
    except OSError:
        os.close(read_end)
        raise
    finally:
        os.close(write_end)
    return process, read_end


def _play(case: Case, command: _Command, timeout: float) -> _Played:
    """Runs the session until a deciding event, its end or the time limit, and ends it.

    stderr goes to a file, not a pipe: a session that fills it must not block on it.
    """
    tally = _Tally()
    with tempfile.TemporaryFile() as errors, signals_end_group() as guard:
        try:
            process, descriptor = _launch(command, errors)
        except OSError as error:
            return _Played(tally, problem=f"cannot start claude: {error.strerror or error}")
        try:
            guard.arm(process.pid)
            problem, decided = _watch(case, tally, descriptor, timeout)
        finally:
            stop_group(process, STOP_GRACE)
            os.close(descriptor)
        return _Played(tally, read_back(errors), problem, decided)


# Grading


def _first_line(text: str, token: str) -> str:
    lines = _mask(text, token).strip().splitlines()
    return lines[0].strip()[:REASON_LIMIT] if lines else ""


def _error_reason(token: str, played: _Played, cost: float | None) -> str:
    """Why the run is an error, or "" when it has something to grade."""
    if played.problem:
        return played.problem
    if not played.decided and not played.tally.ended_well:
        reason = _first_line(played.tally.error_text or played.stderr, token)
        return reason or "claude ended without a result"
    if cost is None:
        return "the model has no price and the stream has no total cost"
    return ""


def _outcome(case: Case, token: str, played: _Played) -> Outcome:
    cost, lower_bound = _cost(played.tally)
    events = tuple(played.tally.events)
    reason = _error_reason(token, played, cost)
    if reason:
        return Outcome(Status.ERRORED, (reason,), cost, events, lower_bound)
    missed = failures(case, events)
    status = Status.FAILED if missed else Status.PASSED
    return Outcome(status, tuple(missed), cost, events, lower_bound)


# The throwaway root


def _path() -> str:
    return os.environ.get("PATH", os.defpath)


def _git(folder: Path, *args: str) -> str:
    """Runs git in `folder` under an invented identity, without signing and without the user's
    git configuration, and gives its output."""
    environment = {
        "PATH": _path(),
        "HOME": str(folder),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    try:
        done = run_reaped(
            ["git", *GIT_OPTIONS, *args], timeout=GIT_TIMEOUT, cwd=folder, env=environment
        )
    except subprocess.TimeoutExpired as error:
        raise SetupError(f"git {args[0]} in {folder} took more than {GIT_TIMEOUT:g} s") from error
    if done.returncode != 0:
        raise SetupError(f"git {args[0]} in {folder} failed: {_first_line(done.stderr, '')}")
    return done.stdout


def _make_repo(
    folder: Path,
    source: Path | None,
    empty_folders: Sequence[str],
    *,
    default_file: tuple[str, str] | None = None,
) -> None:
    """A git repo at `folder` with one commit: the files of `source`, or `empty_folders`, and the
    `(name, text)` of `default_file` unless `source` has a file of that name."""
    if source is None:
        folder.mkdir(parents=True)
        for name in empty_folders:
            (folder / name).mkdir()
    else:
        shutil.copytree(source, folder, symlinks=True)
    if default_file is not None and not os.path.lexists(folder / default_file[0]):
        (folder / default_file[0]).write_text(default_file[1], encoding="utf-8")
    _git(folder, "init", "-q")
    _git(folder, "add", "-A")
    _git(folder, "commit", "-q", "--allow-empty", "-m", "Initial commit")


def _tracked_files(repo: Path) -> list[str]:
    try:
        listing = _git(repo, "ls-files", "-z")
    except SetupError as error:
        raise SetupError(f"--coven must be a git repository: {error}") from error
    return [name for name in listing.split("\0") if name]


def _drop_dependencies(manifest: Path) -> None:
    """Claude Code loads coven from a directory only when its manifest names no dependency."""
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SetupError(f"{manifest} cannot be read as JSON: {error}") from error
    if not isinstance(data, dict):
        raise SetupError(f"{manifest} must hold a JSON object")
    data.pop("dependencies", None)
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _copy_coven(source: Path, target: Path) -> None:
    """The files git tracks in `source` except `NOT_COPIED`, as they are now, and no dependencies."""
    for name in _tracked_files(source):
        origin = source / name
        if name.startswith(NOT_COPIED):
            continue
        if not os.path.lexists(origin):  # tracked, and deleted in the working tree
            continue
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target / name, follow_symlinks=False)
    _drop_dependencies(target / ".claude-plugin" / "plugin.json")


def _write_config(home: Path, store: Path) -> None:
    folder = home / ".config" / "coven"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"memory_path": str(store)}), encoding="utf-8")


def _tool_rules(root: Path) -> list[str]:
    return [
        *TOOL_RULES,
        # The exact path: a wildcard after -C would let other git options through.
        f"Bash(git -C {root}/work worktree add *)",
        # A real PM may make a folder and a branch, so the rig must not refuse what it would allow.
        f"Bash(mkdir {root}/*)",
        f"Bash(mkdir -p {root}/*)",
        "Bash(git checkout -b *)",
        "Bash(git switch -c *)",
        f"Read(/{root}/**)",
        f"Write(/{root}/work/**)",
        f"Edit(/{root}/work/**)",
    ]


def _argv(case: Case, setup: Setup, root: Path) -> list[str]:
    argv = ["claude", "-p"]
    if case.role is Role.PM:
        argv += ["--agent", PM_AGENT]
    argv += [
        *("--plugin-dir", str(root / "plugins" / "coven")),
        *("--plugin-dir", str(root / "plugins" / "superpowers")),
        *("--setting-sources", "project"),
        *("--permission-mode", "dontAsk"),
    ]
    if setup.model is not None:
        argv += ["--model", setup.model]
    # --allowedTools takes a list: another option must stand between it and the brief.
    argv += [
        *("--max-budget-usd", f"{setup.budget_usd:.4f}"),
        *("--allowedTools", *_tool_rules(root)),
        *("--output-format", "stream-json"),
        "--verbose",
        case.brief,
    ]
    return argv


def _environment(case: Case, setup: Setup, root: Path) -> dict[str, str]:
    environment = {
        "PATH": _path(),
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "HOME": str(root / "home"),
        # Claude Code leaves empty folders under /tmp/claude-<uid>/ otherwise.
        TEMPORARY_VARIABLE: str(root / TEMPORARY_FOLDER),
        LOGIN_VARIABLE: setup.token,
    }
    if case.role is Role.PM:
        environment[ROLE_VARIABLE] = "pm"
    return environment


def _prepare(case: Case, setup: Setup, root: Path) -> _Command:
    """Builds what the session starts from under `root`, and says how to start it."""
    home, work, store, plugins = (root / name for name in ("home", "work", "store", "plugins"))
    (root / TEMPORARY_FOLDER).mkdir()
    _write_config(home, store)
    _make_repo(work, case.files, ())
    _make_repo(store, case.store, EMPTY_STORE, default_file=STORE_ATTRIBUTES)
    _copy_coven(setup.coven, plugins / "coven")
    shutil.copytree(setup.superpowers, plugins / "superpowers", symlinks=True)
    return _Command(_argv(case, setup, root), _environment(case, setup, root), work)


def run_once(case: Case, setup: Setup, root: Path) -> Outcome:
    """Plays `case` once, with everything it needs built under the empty folder `root`."""
    root = root.resolve()
    played = _play(case, _prepare(case, setup, root), setup.timeout)
    # The session is ended, and the root, its transcripts with it, is not deleted yet.
    transcripts = _read_transcripts(root / "home")
    gap = transcripts.gap(played.tally.usage)
    played.tally.usage.update(transcripts.usage)
    outcome = _outcome(case, setup.token, played)
    # A session's own total does not rest on the transcripts, and `unknown` says enough by itself.
    if outcome.lower_bound and outcome.cost_usd is not None:
        return replace(outcome, cost_gap=gap)
    return outcome


# Arguments


class _UsageError(Exception):
    """What the user typed cannot be used; the message is one line for stderr."""


class _OneLineParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _UsageError(message)


@dataclass(frozen=True)
class _Plan:
    cases: list[Case]
    setup: Setup
    runs: int
    keep: bool


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is less than 1")
    return value


def _positive_number(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a number above 0")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = _OneLineParser(description="Play role cases in a throwaway home and grade them.")
    parser.add_argument("--suite", choices=("roles", "decisions"), default="roles")
    parser.add_argument(
        "--case", default="*", help="glob of the case folder names within the suite"
    )
    parser.add_argument("--runs", type=_positive_int, default=3, help="runs per case")
    parser.add_argument("--max-cost-usd", type=_positive_number, default=10.0)
    parser.add_argument("--timeout", type=_positive_number, default=900.0, help="seconds per run")
    parser.add_argument("--model", help="the model to run the role with")
    parser.add_argument("--coven", type=Path, default=REPO, help="the coven to measure")
    parser.add_argument("--superpowers", type=Path, help="default: the newest one installed")
    parser.add_argument("--token-file", type=Path, help=f"default: ${LOGIN_VARIABLE}")
    parser.add_argument("--keep", action="store_true", help="write each run's events to results/")
    return parser


def _version(name: str) -> tuple[int, ...] | None:
    if VERSION.fullmatch(name) is None:
        return None
    return tuple(int(part) for part in name.split("."))


def newest_superpowers() -> Path | None:
    """The installed superpowers folder with the highest version number (7.10.0 is above 7.9.0)."""
    base = paths.claude_dir() / "plugins" / "cache" / "claude-plugins-official" / "superpowers"
    if not base.is_dir():
        return None
    numbered = [(_version(folder.name), folder) for folder in base.iterdir() if folder.is_dir()]
    versions = [(version, folder) for version, folder in numbered if version is not None]
    return max(versions, key=lambda pair: pair[0])[1] if versions else None


def _token_text(file: Path | None) -> str:
    if file is None:
        return os.environ.get(LOGIN_VARIABLE, "")
    try:
        mode = file.stat().st_mode
        if mode & GROUP_AND_OTHERS:
            raise _UsageError(f"{file} can be read by others: run chmod 600 on it")
        return file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise _UsageError(f"{file} cannot be read as text ({type(error).__name__})") from error


def _token(file: Path | None) -> str:
    token = _token_text(file).strip()
    if not token:
        raise _UsageError(f"no token: set {LOGIN_VARIABLE}, or name a file with --token-file")
    return token


def _plan(argv: Sequence[str] | None) -> _Plan:
    args = _parser().parse_args(argv)
    superpowers = args.superpowers or newest_superpowers()
    if superpowers is None:
        raise _UsageError("no superpowers plugin found: pass --superpowers DIR")
    for option, folder in (("--coven", args.coven), ("--superpowers", superpowers)):
        if not folder.is_dir():
            raise _UsageError(f"{option}: {folder} is not a folder")
    token = _token(args.token_file)
    try:
        cases = load_cases(DECISION_CASES if args.suite == "decisions" else CASES, args.case)
    except CaseError as error:
        raise _UsageError(str(error)) from error
    setup = Setup(
        args.coven.resolve(),
        superpowers.resolve(),
        token,
        args.model,
        args.timeout,
        args.max_cost_usd,
    )
    return _Plan(cases, setup, args.runs, args.keep)


# The run


@contextlib.contextmanager
def _exit_on_signal() -> Iterator[None]:
    """While inside, TERM and HUP end this process with 128 plus the signal number.

    They end it through the `finally` clauses, so the temporary roots are deleted. A running
    session is ended first by `signals_end_group`, which calls this handler after killing it.
    """

    def leave(signum: int, _frame: FrameType | None) -> NoReturn:
        raise SystemExit(128 + signum)

    previous = {signum: signal.signal(signum, leave) for signum in PARENT_SIGNALS}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def _run_in_new_root(case: Case, setup: Setup) -> Outcome:
    with tempfile.TemporaryDirectory(prefix="home-") as root:
        return run_once(case, setup, Path(root))


def _keep(folder: Path, case: Case, number: int, outcome: Outcome, token: str) -> None:
    """Writes the run's events, with the token masked."""
    record = {
        "status": outcome.status,
        "reasons": list(outcome.reasons),
        "cost_usd": outcome.cost_usd,
        "lower_bound": outcome.lower_bound,
        "cost_gap": outcome.cost_gap,
        "events": [{"kind": e.kind, "tool": e.tool, "text": e.text} for e in outcome.events],
    }
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record, ensure_ascii=False, indent=2)
    (folder / f"{case.name}-{number}.json").write_text(_mask(text, token), encoding="utf-8")


type Results = dict[str, list[Outcome | None]]


def _warning(case_name: str, number: int, gap: Gap) -> str:
    return f"{case_name} run {number}: {gap}, so {gap.effect}"


def _run_all(plan: _Plan) -> Results:
    """Every planned run in turn, while the spend is under the limit; None for one left out."""
    results: Results = {case.name: [] for case in plan.cases}
    kept = RESULTS / datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    limit = plan.setup.budget_usd
    spent = 0.0
    # A run's cost is unknown or far too low: the limit cannot be kept, so none starts.
    cannot_keep = False
    for case, number in product(plan.cases, range(1, plan.runs + 1)):
        outcome = None
        if spent < limit and not cannot_keep:
            outcome = _run_in_new_root(case, replace(plan.setup, budget_usd=limit - spent))
            gap = outcome.cost_gap
            cannot_keep = outcome.cost_usd is None or (gap is not None and gap.far_too_low)
            spent += outcome.cost_usd or 0.0
            if gap is not None:  # said at once, not only under the table at the end
                print(f"run.py: warning: {_warning(case.name, number, gap)}", file=sys.stderr)
            if plan.keep:
                _keep(kept, case, number, outcome, plan.setup.token)
        results[case.name].append(outcome)
    return results


HEADER = ("case", "pass", "fail", "error", "not run", "cost", "first reason")


def _spent(ran: Sequence[Outcome]) -> str:
    """The cost cell: `unknown` when a run has no cost, never a sum that leaves it out as $0."""
    known = [outcome.cost_usd for outcome in ran if outcome.cost_usd is not None]
    if len(known) < len(ran):
        return "unknown"
    bound = AT_LEAST if any(outcome.lower_bound for outcome in ran) else ""
    return f"{bound}${sum(known):.4f}"


def _cells(name: str, outcomes: Sequence[Outcome | None]) -> tuple[str, ...]:
    ran = [outcome for outcome in outcomes if outcome is not None]
    counts = Counter(outcome.status for outcome in ran)
    # An error's reason comes first: a failed run's must not hide why another one errored.
    by_status = sorted(ran, key=lambda outcome: outcome.status is not Status.ERRORED)
    reason = next((outcome.reasons[0] for outcome in by_status if outcome.reasons), "")
    return (
        name,
        str(counts[Status.PASSED]),
        str(counts[Status.FAILED]),
        str(counts[Status.ERRORED]),
        str(len(outcomes) - len(ran)),
        _spent(ran),
        " ".join(reason.split()),
    )


def _table(results: Results) -> str:
    rows = [HEADER, *(_cells(name, outcomes) for name, outcomes in results.items())]
    widths = [max(len(row[column]) for row in rows) for column in range(len(HEADER) - 1)]
    lines = []
    for row in rows:
        numbers = (cell.rjust(widths[column]) for column, cell in enumerate(row[1:-1], start=1))
        lines.append("  ".join([row[0].ljust(widths[0]), *numbers, row[-1]]).rstrip())
    return "\n".join(lines) + "\n"


def _notes(results: Results) -> str:
    """What the table's cost cells leave unsaid: what `>=` means, and which figures fall short."""
    rows = (_cells(name, outcomes) for name, outcomes in results.items())
    lines = []
    if any(row[HEADER.index("cost")].startswith(AT_LEAST) for row in rows):
        lines.append(LOWER_BOUND_NOTE)
    lines.extend(
        _warning(name, number, outcome.cost_gap) + "\n"
        for name, outcomes in results.items()
        for number, outcome in enumerate(outcomes, start=1)
        if outcome is not None and outcome.cost_gap is not None
    )
    return "\n" + "".join(lines) if lines else ""


def _incomplete(results: Results) -> bool:
    """Whether a planned run had an error or was left out."""
    return any(
        outcome is None or outcome.status is Status.ERRORED
        for outcomes in results.values()
        for outcome in outcomes
    )


def main(argv: Sequence[str] | None = None) -> int:
    try:
        plan = _plan(argv)
        with _exit_on_signal():
            results = _run_all(plan)
    except (_UsageError, SetupError) as error:
        print(f"run.py: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(_table(results) + _notes(results))
    return 1 if _incomplete(results) else 0


if __name__ == "__main__":
    sys.exit(main())
