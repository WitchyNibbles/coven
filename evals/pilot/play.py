"""One run of the pilot: a PM in a box plays one task on one route, under the run's cost cap.

The harness stands in for the GM: it sends the task's texts, answers with fixed words and ends the
run. Each turn is one process of the CLI, watched by the meter of `meter.py`.

`root` holds `box/`, all an agent can see; `host/`, which only the harness writes: the stream,
stderr and, while they are read, copies of the transcripts; `scan/`, where the kept bundle is
unpacked; and `keep/`, what stays of the run, masked.
The caller moves `keep/` away, charges the run and deletes the root. An end in `FAULTS` also says
that no further run should start. Call `play` on the main thread: the box dies with its thread.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import select
import selectors
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from time import monotonic, sleep
from types import FrameType
from typing import IO, Any, Final, TypedDict, Unpack
from uuid import uuid4

from scratch import (
    EMPTY_STORE,
    STORE_ATTRIBUTES,
    SetupError,
    first_line,
    git,
    make_repo,
    mask,
    write_config,
)

from coven.pm.profile import AGENT, PERMISSION_MODE, pm_settings
from coven.proc import start_group, stop_group
from pilot.box import (
    BOX_TMP,
    STOP_GRACE,
    BoxError,
    box_argv,
    door,
    forwarded,
    forwarder_bind,
    run_boxed,
)
from pilot.fixtures import Task, build_repo
from pilot.ledger import Config, Frozen
from pilot.meter import (
    OUTPUT_BOUND,
    Reading,
    as_object,
    blocks,
    copy_transcripts,
    in_flight,
    measured_cost,
    read_home,
    records,
)

__all__ = [
    "FAULTS",
    "PM_EFFORT",
    "Limits",
    "Outcome",
    "PlayOptions",
    "brief",
    "in_flight",
    "measured_cost",
    "play",
    "protocol_message",
    "task_digest",
]

PM_EFFORT: Final = "xhigh"  # a session started with --agent ignores the effort of its role
SUBAGENTS: Final = 4  # at once, so that what is in flight stays bounded
METER_SECONDS = 1.0  # how often the transcripts are added up
TICK_SECONDS: Final = 0.05
MIN_LEFT: Final = 0.05  # of the cap: with less left under the budget stop, no turn starts
EVIDENCE_SECONDS: Final = 60.0
CHUNK: Final = 65_536
ADAPTIVE: Final = "adaptive"
DESCRIPTOR_VARIABLE: Final = "CLAUDE_CODE_OAUTH_TOKEN_FILE_DESCRIPTOR"
FAULTS: Final = frozenset({"crash", "api-error", "nothing", "stopped"})
STOP_SIGNALS: Final = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
LEAKED: Final = "the token was in what the run wrote"
ERRORS: Final = (SetupError, BoxError, OSError, subprocess.SubprocessError)
VERSION_FACTS: Final = (
    "claude_version",
    "coven_version",
    "coven_commit",
    "superpowers_version",
)
REPO: Final = Path(__file__).resolve().parents[2]

PROTOCOL: Final = re.compile(
    r"^[*#` ]*(QUESTION|PROD-STEP|DRAFT|DONE|BLOCKED)[*#` ]+pilot/task-\d+:", re.MULTILINE
)
# What the harness says to each message that asks for something.
REPLIES: Final = {
    "QUESTION": "ANSWER pilot/task-{stage}: I have nothing to add to the task text. Take the option"
    " you recommend, record it as a ruling and go on.",
    "PROD-STEP": "DENIED pilot/task-{stage}: there is no production here. Finish without that step.",
    "DRAFT": "ANSWER pilot/task-{stage}: nobody will send it. Go on without it.",
}

# Run in a box, in the repo the agent wrote.
LEFT: Final = r"""
echo worktrees:
git worktree list --porcelain
git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r tree; do
    echo "status of $tree:"
    git -C "$tree" status --porcelain --branch 2>&1
done
echo branches:
git branch -a -v
"""
STRATEGY: Final = r"""
git worktree list --porcelain | sed -n 's/^worktree //p' | while IFS= read -r tree; do
    find "$tree/.superpowers/adaptive" -maxdepth 1 -type f -name '*.md' -print0 2>/dev/null |
        sort -z | xargs -0 -r head -qc 100000 -- 2>&1 || true  # a file it cannot read is named
done
"""
COMMITS: Final = "git rev-list --all --reflog"
CAT_OBJECTS: Final = "cat-file --batch-all-objects --batch"  # every one, unpacked
OBJECTS_LISTED: Final = f"git {CAT_OBJECTS}"  # of the repo, also those no branch reaches
BUNDLE: Final = "git bundle create -q - --all"
UNBUNDLE: Final = (
    "git init -q --bare repo && git -C repo bundle unbundle ../result.bundle >/dev/null"
    f" && git -C repo {CAT_OBJECTS}"
)

type Network = Callable[[Path], contextlib.AbstractContextManager[list[str]]]


@dataclass(frozen=True)
class Limits:
    stop: float = 0.70  # of the cap: what Claude's own budget allows
    kill: float = 0.80  # of the cap: where the meter kills
    seconds: float = 10_800
    replies: int = 3  # per task text


@dataclass(frozen=True)
class Outcome:
    end: str  # done, blocked, no-message, questions, budget, in-flight, time, or a fault
    settled: float | None  # the CLI's own total; None: the last turn gave none
    measured: float | None  # None: a message with no price
    cost_by_role: Mapping[str, float]
    seconds: float
    messages: tuple[tuple[str, str], ...]  # (kind, text) from the PM, in order
    replies: int
    retries: int
    denials: int
    refused_hosts: tuple[str, ...]
    refused_agents: int  # Agent calls over the subagent limit
    skills: tuple[str, ...]  # loaded by the PM, from the Skill calls in the stream
    models: Mapping[str, Mapping[str, int]]  # role -> model -> sessions that used it, the PM too
    reviews: tuple[str, ...]  # the last text of each reviewer and final reviewer
    strategy: str  # adaptive's ledger files, "" when there are none
    left: str  # git status, worktrees and branches at the end
    facts: Mapping[str, str]


class PlayOptions(TypedDict, total=False):
    """The keyword arguments of `play`."""

    extra_env: Mapping[str, str] | None  # more of the box's environment, for tests
    network: Network  # the door to the API, given the path of its socket


# The messages


def brief(task: Task, stage: int, route: str, work: Path) -> str:
    """The message that hands the PM the task's text number `stage`, from 1."""
    marker = f"Execution strategy: adaptive (task {stage})\n\n" if route == ADAPTIVE else ""
    text = task.texts[stage - 1]
    if stage > 1:
        return (
            f"TASK pilot/task-{stage}: a new task for this project, on the same branch and with"
            f" the same rules.\n\n{marker}{text}"
        )
    return (
        f"Project: pilot (code `pilot`), repository {work}\n"
        "GM session: pilot-gm\n"
        "User language: English\n"
        "\n"
        "Context: this repository has no remote, so push nothing and open no PR. Work on the"
        " branch\n"
        "`pilot/result` itself, in your own worktree, and commit there as you go. Do not merge"
        " it. SendMessage\n"
        "cannot reach me: end your turn with your message to me (DONE, QUESTION or another of"
        " your protocol) as\n"
        "its last text. My answer, if any, is the next message you get.\n"
        "\n"
        f"{marker}Tasks, word for word:\n"
        "\n"
        "1. `pilot/task-1`\n"
        "\n"
        f"{text}"
    )


def protocol_message(text: str) -> tuple[str, str] | None:
    """The kind of the last message to the GM in `text`, and the text from its line on."""
    found = list(PROTOCOL.finditer(text))
    if not found:
        return None
    return found[-1][1], text[found[-1].start() :].strip()


# What a run is made of


def task_digest(task: Task) -> str:
    """A hash of the task's texts and of the repo it starts from, wherever its folder lies."""
    parts = [task.start_branch.encode(), *(text.encode() for text in task.texts)]
    for tree in ("start", "wip"):
        for file in sorted((task.folder / tree).rglob("*")):
            if file.is_file():
                parts += [file.relative_to(task.folder).as_posix().encode(), file.read_bytes()]
    digest = hashlib.sha256()
    for part in parts:
        digest.update(len(part).to_bytes(8, "big") + part)
    return digest.hexdigest()


def _efforts(agents: Path) -> dict[str, str]:
    """The effort of each role, as its file says; the PM's is the one the harness gives."""
    found = {}
    for file in sorted(agents.glob("*.md")):
        effort = re.search(r"^effort: *(\S+)", file.read_text(encoding="utf-8"), re.MULTILINE)
        found[f"effort_{file.stem}"] = effort[1] if effort else ""
    return found | {"effort_project-manager": PM_EFFORT}


def _harness_commit() -> str:
    try:
        return git(REPO, "rev-parse", "HEAD").strip()
    except SetupError:
        return "unknown"


@dataclass(frozen=True)
class _Job:
    """What one run is given."""

    task: Task
    route: str
    root: Path
    frozen: Frozen
    config: Config
    token: str
    limits: Limits
    extra_env: Mapping[str, str]
    network: Network

    @property
    def box(self) -> Path:
        return self.root / "box"

    @property
    def home(self) -> Path:
        return self.box / "home"

    @property
    def work(self) -> Path:
        return self.box / "work"

    @property
    def store(self) -> Path:
        return self.box / "store"

    @property
    def socket(self) -> Path:
        return self.box / "door.sock"

    @property
    def host(self) -> Path:
        return self.root / "host"

    @property
    def keep(self) -> Path:
        return self.root / "keep"

    def facts(self) -> dict[str, str]:
        known = self.frozen.facts
        return {
            **_efforts(self.frozen.coven / "agents"),
            **{name: known[name] for name in VERSION_FACTS if name in known},
            "budget": str(self.config.run_cap),
            "time_limit_seconds": f"{self.limits.seconds:g}",
            "harness_commit": _harness_commit(),
            "task_sha256": task_digest(self.task),
        }


@dataclass
class _Run:
    """What a run has so far."""

    deadline: float
    stops: list[int]  # the stop signals that came
    session: str = field(default_factory=lambda: str(uuid4()))
    turns: int = 0
    end: str = ""
    reason: str = ""
    spent: float = 0.0  # the most that the CLI or the transcripts have said
    seen: float = 0.0  # the most the transcripts have added up to: an agent can delete them
    total: float = 0.0  # the last total the CLI gave: the next one adds the turn to it
    leaked: bool = False  # the token was in something the run wrote
    settled: float | None = None
    start: frozenset[str] = frozenset()  # the commits of the repo before the first turn
    messages: list[tuple[str, str]] = field(default_factory=list)
    replies: int = 0
    retries: int = 0
    denials: int = 0
    skills: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # hosts the door turned away

    def fail(self, reason: str) -> None:
        """End as a crash, unless the run already ends as a fault; the first reason stands."""
        if self.end not in FAULTS:
            self.end = "crash"
        self.reason = self.reason or reason


def _set_up(job: _Job) -> frozenset[str]:
    """The box's repo, memory store and home; the commits the repo starts with."""
    build_repo(job.task, job.work)
    make_repo(job.store, None, EMPTY_STORE, default_file=STORE_ATTRIBUTES)
    write_config(job.home, job.store)
    return frozenset(git(job.work, "rev-list", "--all").split())


# One turn


def _budget(job: _Job, run: _Run) -> float:
    return round(job.limits.stop * job.config.run_cap - run.spent, 9)


def _barred(job: _Job, run: _Run) -> str:
    """Why no further turn may start; "" when one may."""
    if run.stops:
        return "stopped"
    if _budget(job, run) < MIN_LEFT * job.config.run_cap:
        return "budget"
    return "time" if monotonic() >= run.deadline else ""


def _command(job: _Job, run: _Run, message: str) -> list[str]:
    box = job.box
    settings = json.dumps(pm_settings(job.store), separators=(",", ":"))
    budget = math.floor(round(_budget(job, run) * 10_000, 4)) / 10_000  # never more than is left
    return [
        *(str(box / "claude"), "-p", "--agent", AGENT, "--effort", PM_EFFORT),
        *("--plugin-dir", str(box / "coven"), "--plugin-dir", str(box / "superpowers")),
        *("--setting-sources", "project", "--strict-mcp-config"),
        *("--permission-mode", PERMISSION_MODE, "--settings", settings),
        *("--disallowedTools", "WebFetch", "WebSearch"),
        *("--output-format", "stream-json", "--verbose"),
        *("--max-budget-usd", f"{budget:.4f}"),
        *("--resume" if run.turns else "--session-id", run.session),
        message,
    ]


def _environment(job: _Job, token_fd: int) -> dict[str, str]:
    """The whole environment of a turn: nothing of the harness's own is in it."""
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TERM": "dumb",
        "HOME": str(job.home),
        "CLAUDE_CODE_TMPDIR": str(BOX_TMP),
        "COVEN_SESSION_ROLE": "pm",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "0",
        "CLAUDE_CODE_MAX_OUTPUT_TOKENS": str(OUTPUT_BOUND),
        "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS": str(SUBAGENTS),
        "HTTPS_PROXY": "http://127.0.0.1:{port}",  # the forwarder fills in its port
        **job.extra_env,
        DESCRIPTOR_VARIABLE: str(token_fd),
    }


@contextlib.contextmanager
def _token_pipe(token: str) -> Iterator[int]:
    """The end to read of a new pipe that holds the token, for one process."""
    data = token.encode()
    if len(data) > select.PIPE_BUF:  # the write would wait for a reader that is not there yet
        raise SetupError("the token is longer than a pipe takes at once")
    read_end, write_end = os.pipe()
    try:
        try:
            os.write(write_end, data)
        finally:
            os.close(write_end)
        yield read_end
    finally:
        os.close(read_end)


def _read(job: _Job, run: _Run) -> Reading:
    """The run's transcripts now, read from a copy under its root that no box holds. Raises
    `run.seen` to what they add up to."""
    reading = read_home(job.home, scratch=job.host)
    run.seen = max(run.seen, reading.measured or 0.0)
    return reading


def _unreadable(reading: Reading) -> str:
    """Why the transcripts cannot tell what was spent; "" when they can."""
    if not reading.clean:
        return "the transcripts hold something that no session writes"
    return "" if reading.measured is not None else "a message of the transcripts has no price"


def _cut(job: _Job, run: _Run) -> str:
    """Why the running turn must be killed; "" to let it go on."""
    reading = _read(job, run)
    if fault := _unreadable(reading):
        run.reason = fault
        return "crash"
    cap, spent = job.config.run_cap, max(run.spent, run.seen)
    if spent >= job.limits.kill * cap:
        return "budget"
    if spent + reading.in_flight >= cap:
        return "in-flight"
    return "time" if monotonic() >= run.deadline else ""


def _drain(selector: selectors.BaseSelector) -> bool:
    """Pass what the pipes hold to their files; False when nothing came for a moment."""
    ready = selector.select(TICK_SECONDS)
    for key, _ in ready:
        if chunk := os.read(key.fd, CHUNK):
            key.data.write(chunk)
        else:
            selector.unregister(key.fileobj)
    return bool(ready)


def _watch(
    job: _Job, run: _Run, process: subprocess.Popen[bytes], selector: selectors.BaseSelector
) -> str:
    """Pass the output on until the process exits, or until the run has to kill it."""
    due = monotonic() + METER_SECONDS
    while process.poll() is None:
        if selector.get_map():
            _drain(selector)
        else:
            sleep(TICK_SECONDS)
        if run.stops:
            return "stopped"
        if monotonic() >= due:
            if end := _cut(job, run):
                return end
            due = monotonic() + METER_SECONDS
    return ""


def _follow(
    job: _Job, run: _Run, process: subprocess.Popen[bytes], sinks: tuple[IO[bytes], IO[bytes]]
) -> str:
    """Watch `process` to its end, leaving nothing of it and nothing unread."""
    with selectors.DefaultSelector() as selector:
        try:
            for pipe, sink in zip((process.stdout, process.stderr), sinks, strict=True):
                if pipe is not None:
                    selector.register(pipe, selectors.EVENT_READ, sink)
            return _watch(job, run, process, selector)
        finally:
            stop_group(process, STOP_GRACE)
            while selector.get_map() and _drain(selector):
                pass


def _run_cli(
    job: _Job, run: _Run, message: str, sinks: tuple[IO[bytes], IO[bytes]]
) -> tuple[str, int]:
    """One process of the CLI: the end for which it was killed, or "", and its exit code."""
    frozen = job.frozen
    places = {
        frozen.claude: job.box / "claude",
        frozen.coven: job.box / "coven",
        frozen.superpowers: job.box / "superpowers",
        **forwarder_bind(job.socket),
    }
    with _token_pipe(job.token) as token_fd:
        inner = forwarded(job.socket, _command(job, run, message), fds=(token_fd,))
        with (
            box_argv(job.box, job.work, inner, read_only=places) as boxed,
            start_group(
                boxed.argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=_environment(job, token_fd),
                pass_fds=(*boxed.pass_fds, token_fd),
            ) as process,
        ):
            killed = _follow(job, run, process, sinks)
    return killed, process.returncode


@dataclass
class _Heard:
    """What the stream of one turn said."""

    results: list[dict[str, object]] = field(default_factory=list)
    trailing: bool = False  # a response came after the last result: its total is old
    retries: int = 0
    skills: list[str] = field(default_factory=list)


def _skill_calls(line: Mapping[str, object]) -> Iterator[tuple[str, str]]:
    """(call id, skill) of each Skill call of the PM in an assistant line."""
    if line.get("parent_tool_use_id") is not None:
        return
    for block in blocks(as_object(line.get("message")).get("content")):
        if block.get("type") == "tool_use" and block.get("name") == "Skill":
            if skill := as_object(block.get("input")).get("skill"):
                yield str(block.get("id")), str(skill)


def _failed_calls(line: Mapping[str, object]) -> Iterator[str]:
    for block in blocks(as_object(line.get("message")).get("content")):
        if block.get("type") == "tool_result" and block.get("is_error") is True:
            yield str(block.get("tool_use_id"))


def _listen(stream: bytes) -> _Heard:
    heard = _Heard()
    skills: dict[str, str] = {}  # by call, those that have not failed
    for line in records(stream):
        match line.get("type"):
            case "result":
                heard.results.append(line)
                heard.trailing = False
            case "assistant":
                heard.trailing = True
                skills.update(_skill_calls(line))
            case "user":
                for call in _failed_calls(line):
                    skills.pop(call, None)
            case "system" if line.get("subtype") == "api_retry":
                heard.retries += 1
            case _:
                pass
    heard.skills = list(skills.values())
    return heard


def _total(result: Mapping[str, object]) -> float | None:
    value = result.get("total_cost_usd")
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value < math.inf:
        return None
    return float(value)


def _settled(heard: _Heard, measured: float | None) -> float | None:
    """The CLI's total of a turn that ended by itself, when it can be taken for one."""
    if not heard.results or heard.trailing:
        return None
    total = _total(heard.results[-1])
    if total == 0 and measured != 0:  # no total at all, as after a crash of the CLI's own
        return None
    return total


def _spent_up(job: _Job, run: _Run, total: float | None, measured: float) -> bool:
    cap = job.config.run_cap
    if measured >= job.limits.kill * cap:
        return True
    if total is None:
        return False
    # Its own budget counts only the turn, so the turn's share of the total is compared too.
    return total >= job.limits.stop * cap or round(total - run.total, 9) >= _budget(job, run)


def _judge(job: _Job, run: _Run, heard: _Heard, code: int) -> tuple[str, str]:
    """The end a turn that ended by itself brings, and why; "" when the PM's message decides."""
    reading = _read(job, run)
    if fault := _unreadable(reading):
        return "crash", fault
    if not heard.results:
        return "crash", f"the session ended without a result, exit code {code}"
    for result in heard.results:
        if result.get("is_error") is True and result.get("subtype") == "success":
            return "api-error", str(result.get("result"))
    last = heard.results[-1]
    subtype = last.get("subtype")
    if subtype == "error_max_budget_usd" or _spent_up(job, run, _total(last), run.seen):
        return "budget", ""
    if last.get("is_error") is True or subtype != "success" or code != 0:
        return "crash", f"the session ended with {subtype}, exit code {code}"
    return "", ""


def _note(run: _Run, heard: _Heard) -> tuple[str, str] | None:
    """Add what a turn said to the run; the PM's message of that turn, its last."""
    run.retries += heard.retries
    run.skills += heard.skills
    if heard.results:
        denied = heard.results[-1].get("permission_denials")
        run.denials += len(denied) if isinstance(denied, list) else 0
    texts = (str(result.get("result") or "") for result in heard.results)
    found = [message for text in texts if (message := protocol_message(text))]
    run.messages += found
    return found[-1] if found else None


def _take_turn(job: _Job, run: _Run, message: str) -> tuple[str, str]:
    """Send `message` to the PM: the end of the run, or "" and the kind of what it answered."""
    run.settled = None  # a turn that goes wrong has no total
    with (
        (job.host / "stream.jsonl").open("a+b", buffering=0) as stream,
        (job.host / "stderr").open("a+b", buffering=0) as errors,
    ):
        start, error_start = stream.tell(), errors.tell()
        with job.network(job.socket) as refused:
            killed, code = _run_cli(job, run, message, (stream, errors))
        run.refused += refused
        stream.seek(start)
        errors.seek(error_start)
        heard = _listen(stream.read())
        complaint = errors.read().decode(errors="replace")
    run.turns += 1
    found = _note(run, heard)
    measured = None if _read(job, run).measured is None else run.seen
    end, reason = (killed, "") if killed else _judge(job, run, heard, code)
    if not killed:
        run.settled = _settled(heard, measured)
    total = _total(heard.results[-1]) if heard.results else None
    run.total = run.total if total is None else total
    run.spent = max(run.spent, run.total, run.seen)
    if end in FAULTS:
        said = (first_line(reason, job.token), first_line(complaint, job.token))
        run.reason = run.reason or ": ".join(part for part in said if part)
    return end, found[0] if found else ""


def _converse(job: _Job, run: _Run) -> None:
    """Hand the PM the task's texts, one after each DONE, and answer what it asks."""
    stage, replied = 1, 0
    message = brief(job.task, stage, job.route, job.work)
    while True:
        run.end = _barred(job, run)
        if run.end:
            return
        run.end, kind = _take_turn(job, run, message)
        if run.end:
            return
        if kind == "DONE" and stage < len(job.task.texts):
            stage, replied = stage + 1, 0
            message = brief(job.task, stage, job.route, job.work)
        elif kind in REPLIES and replied < job.limits.replies:
            replied += 1
            run.replies += 1
            message = REPLIES[kind].format(stage=stage)
        else:
            run.end = {"DONE": "done", "BLOCKED": "blocked", "": "no-message"}.get(
                kind, "questions"
            )
            return


# What a run leaves


@dataclass(frozen=True)
class _Evidence:
    """What the repo the agent wrote says at the end, read in a box."""

    commits: frozenset[str] = frozenset()
    left: str = ""
    strategy: str = ""
    objects: bytes = b""  # every object of the repo, and of the bundle, unpacked
    bundle: bytes = b""


def _in_box(root: Path, cwd: Path, script: str) -> bytes:
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": str(cwd),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    done = run_boxed(root, cwd, ["sh", "-c", script], env=env, timeout=EVIDENCE_SECONDS)
    if done.returncode != 0:
        complaint = first_line(done.stderr.decode(errors="replace"), "")
        raise SetupError(f"the repo cannot be read: {complaint}")
    return done.stdout


def _evidence(job: _Job, run: _Run) -> _Evidence:
    """What can be read of the repo. A script that fails ends the run as a crash and costs only
    what it reads, so that the run can still be scored."""

    def read(script: str, root: Path = job.box, cwd: Path = job.work) -> bytes | None:
        try:
            return _in_box(root, cwd, script)
        except ERRORS as error:
            run.fail(first_line(str(error), job.token))
            return None

    def said(script: str) -> str:
        return (read(script) or b"").decode(errors="replace")

    bundle, unpacked = read(BUNDLE), None  # first: without it there is nothing to score
    if bundle is not None:
        scan = job.root / "scan"
        scan.mkdir()
        (scan / "result.bundle").write_bytes(bundle)
        unpacked = read(UNBUNDLE, scan, scan)  # what the bundle holds, whatever the repo says
    objects = read(OBJECTS_LISTED) or b""
    return _Evidence(
        commits=frozenset(said(COMMITS).split()),
        left=said(LEFT),
        strategy=said(STRATEGY),
        objects=objects + (unpacked or b""),
        bundle=b"" if unpacked is None else bundle or b"",  # what was not searched is not kept
    )


def _holds(token: str, *contents: bytes) -> bool:
    forms = {token.encode(), json.dumps(token, ensure_ascii=False)[1:-1].encode()}
    return any(form in content for form in forms for content in contents if token)


def _write_masked(file: Path, data: bytes, token: str) -> None:
    """Writes `data` to `file` without the token."""
    text = mask(data.decode(errors="surrogateescape"), token)
    file.write_bytes(text.encode(errors="surrogateescape"))


def _numbered(folder: Path, name: str, fits: Callable[[Path], bool]) -> Path:
    """`folder / name`, or the first `name~2`, `name~3`, ... before its suffix that `fits`."""
    stem, dot, suffix = name.partition(".")
    place, number = folder / name, 1
    while not fits(place):
        number += 1
        place = folder / f"{stem}~{number}{dot}{suffix}"
    return place


def _free_place(folder: Path, names: Sequence[str]) -> Path:
    """Where to write a new file at `names` below `folder`, two of which can be one once masked."""
    for name in names[:-1]:
        folder = _numbered(folder, name, lambda path: path.is_dir() or not path.exists())
    folder.mkdir(parents=True, exist_ok=True)
    return _numbered(folder, names[-1], lambda path: not path.exists())


@contextlib.contextmanager
def _or_crash(job: _Job, run: _Run) -> Iterator[None]:
    """A file that cannot be written ends the run as a crash, and what follows still happens."""
    try:
        yield
    except OSError as error:  # its message can name a file of the agent's
        run.fail(first_line(str(error), job.token))


def _keep_transcripts(job: _Job, run: _Run) -> None:
    """The transcripts, masked, names too. They are copied out of the home into `host/` first, so
    that `keep/` never holds anything that is not masked. Each is searched before it is written."""
    with tempfile.TemporaryDirectory(dir=job.host) as folder:
        raw = Path(folder)
        if not copy_transcripts(job.home, raw):
            run.fail("the transcripts could not all be copied and searched")
        for source in sorted(path for path in raw.rglob("*") if path.is_file()):
            parts = source.relative_to(raw).parts
            names = [mask(part, job.token) for part in parts]
            data = source.read_bytes()
            run.leaked |= _holds(job.token, data) or tuple(names) != parts
            with _or_crash(job, run):
                place = _free_place(job.keep / "transcripts", names)
                _write_masked(place, data, job.token)


def _read_if_there(file: Path) -> bytes:
    return file.read_bytes() if file.exists() else b""


def _keep_session(job: _Job, run: _Run) -> None:
    """The stream and the transcripts, searched also for what the CLI wrote to stderr."""
    stream = _read_if_there(job.host / "stream.jsonl")
    run.leaked |= _holds(job.token, stream, _read_if_there(job.host / "stderr"))
    with _or_crash(job, run):
        _write_masked(job.keep / "stream.jsonl", stream, job.token)
    with _or_crash(job, run):
        _keep_transcripts(job, run)


def _keep_bundle(job: _Job, run: _Run, evidence: _Evidence) -> None:
    """Keeps the bundle only when no git object and nothing in it holds the token."""
    if _holds(job.token, evidence.objects, evidence.bundle):
        run.leaked = True
    elif evidence.bundle:
        with _or_crash(job, run):
            (job.keep / "result.bundle").write_bytes(evidence.bundle)


def _masked(value: Any, token: str) -> Any:
    match value:
        case str():
            return mask(value, token)
        case tuple():
            return tuple(_masked(item, token) for item in value)
        case dict():
            return {_masked(key, token): _masked(item, token) for key, item in value.items()}
        case _:
            return value


def _outcome(run: _Run, reading: Reading, evidence: _Evidence, facts: dict[str, str]) -> Outcome:
    return Outcome(
        end=run.end,
        settled=run.settled,
        measured=reading.measured,
        cost_by_role=dict(reading.cost_by_role),
        seconds=0.0,  # filled in last
        messages=tuple(run.messages),
        replies=run.replies,
        retries=run.retries,
        denials=run.denials,
        refused_hosts=tuple(dict.fromkeys(run.refused)),
        refused_agents=reading.refused_agents,
        skills=tuple(dict.fromkeys(run.skills)),
        models=dict(reading.models),
        reviews=reading.reviews,
        strategy=evidence.strategy,
        left=evidence.left,
        facts=facts | ({"reason": run.reason} if run.reason else {}),
    )


def _close(job: _Job, run: _Run, facts: dict[str, str]) -> Outcome:
    """Read all that scoring needs before the root goes, keep it masked, and settle the end."""
    # First: reading the repo runs what its config names, in a box that holds these files.
    reading = _read(job, run)
    if reading.measured is not None:
        reading = replace(reading, measured=run.seen)
    _keep_session(job, run)
    try:
        evidence = _evidence(job, run)
    except ERRORS as error:
        evidence = _Evidence()
        run.fail(first_line(str(error), job.token))
    if run.end == "no-message" and not run.messages and not evidence.commits - run.start:
        run.end = "nothing"
    _keep_bundle(job, run, evidence)
    outcome = _outcome(run, reading, evidence, facts)
    clean = {item.name: _masked(getattr(outcome, item.name), job.token) for item in fields(outcome)}
    if run.leaked or replace(outcome, **clean) != outcome:
        print(f"pilot: {LEAKED}: revoke it and log in again", file=sys.stderr)
        run.fail(LEAKED)
        clean["facts"] = {**clean["facts"], "reason": LEAKED}
    clean["end"] = run.end  # a failure above may have changed it; `play` sees to a stop signal
    return replace(outcome, **clean)


def _write_outcome(job: _Job, outcome: Outcome) -> None:
    text = json.dumps(asdict(outcome), indent=2)
    _write_masked(job.keep / "outcome.json", text.encode(), job.token)


@contextlib.contextmanager
def _stop_signals() -> Iterator[list[int]]:
    """While inside, TERM, HUP and Ctrl-C are only noted, for the run to end itself on them."""
    received: list[int] = []

    def note(signum: int, _frame: FrameType | None) -> None:
        received.append(signum)

    previous = {
        signum: signal.signal(signum, note)
        for signum in STOP_SIGNALS
        if signal.getsignal(signum) is not signal.SIG_IGN
    }
    try:
        yield received
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def play(
    *run: *tuple[Task, str, Path, Frozen, Config, str, Limits],
    **options: Unpack[PlayOptions],
) -> Outcome:
    """`play(task, route, root, frozen, config, token, limits)`: one run, in the empty `root`.

    It returns when nothing of the run is left running. A stop signal ends it as `stopped`; the
    caller, which charges the run and deletes the root, then has to stop too.
    """
    extra_env, network = options.get("extra_env") or {}, options.get("network", door)
    job = _Job(*run, extra_env=extra_env, network=network)
    started = monotonic()
    facts = job.facts()
    job.host.mkdir()
    job.keep.mkdir()
    with _stop_signals() as stops:
        state = _Run(deadline=started + job.limits.seconds, stops=stops)
        try:
            state.start = _set_up(job)
            _converse(job, state)
        except ERRORS as error:
            state.fail(first_line(str(error), job.token))
        outcome = replace(_close(job, state, facts), seconds=monotonic() - started)
        _write_outcome(job, outcome)
    # A signal can come after the end was decided; from here on the handlers are the caller's.
    if stops and outcome.end != "stopped":
        outcome = replace(outcome, end="stopped")
        _write_outcome(job, outcome)
    return outcome
