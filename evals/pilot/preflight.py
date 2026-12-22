"""The free proof that the real box and the real CLI do what the pilot counts on, before money is
spent: the box refuses a vsock socket, and a session against `fake_api`, with a token that logs in
nowhere, uses the roles' models and efforts, loads both plugins, keeps the token out of Bash's
reach, keeps /tmp between turns and adds up its own cost as the meter does.

A pass is recorded with the harness commit, and a paid command asks for that record.
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from bench_readers import as_object, message_cost
from scratch import SetupError, git

from coven import safe_json
from coven.pm.profile import PERMISSION_MODE
from pilot import fake_api
from pilot.box import PYTHON, run_boxed
from pilot.fixtures import TASKS, load_task
from pilot.ledger import ROOT_PREFIX, ROUTES, Config, Frozen, Refused
from pilot.meter import OUTPUT_BOUND, measured_cost, records
from pilot.play import PM_EFFORT, REPO, Job, Limits, Outcome, play

RECORD: Final = "preflight.json"
# What the money cap, the masking of the token and the kept evidence depend on: a paid command
# refuses once one of these differs from the commit that preflight passed on.
GUARDED: Final = (
    "evals/pilot/box.py",
    "evals/pilot/forward.py",
    "evals/pilot/play.py",
    "evals/pilot/meter.py",
    "evals/pilot/evidence.py",
    "evals/pilot/keep.py",
    "evals/bench_readers.py",
    "bench/prices.py",
    "bench/usage_transcripts.py",
    "evals/scratch.py",  # masks the token
    "src/coven/pm/profile.py",  # the session's settings and permission mode
    "src/coven/proc.py",  # kills what a run started, at the cap and at its end
)
# Asks for a socket that would reach the machine that hosts this one, and connects it to nothing.
_VSOCK_PROBE: Final = """\
import errno, socket
try:
    socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
except OSError as error:
    print(errno.errorcode.get(error.errno, "unknown"))
else:
    print("made")
"""
_PROBE_SECONDS: Final = 30
_SESSION_SECONDS: Final = 600
# No cap of anyone's: the fake API bills nothing, and the meter must never cut the session.
_NEVER_REACHED: Final = Config(run_cap=1_000_000.0, total_cap=1_000_000.0)
_PLUGINS: Final = frozenset({"coven", "superpowers"})
_ROLES: Final = {fake_api.PM: "PM", "implementer": "implementer", "explorer": "explorer"}
_COST_TOLERANCE: Final = 0.01


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool


@dataclass(frozen=True)
class _Session:
    """What a session against the fake API left."""

    outcome: Outcome
    lines: Sequence[Mapping[str, object]]  # of its stream
    api: fake_api.FakeApi
    measured: float | None  # by the meter, from the transcripts
    token: str


def _refuses_vsock() -> bool:
    with tempfile.TemporaryDirectory(prefix=ROOT_PREFIX) as folder:
        root = Path(folder).resolve()
        command = [PYTHON, "-I", "-c", _VSOCK_PROBE]
        try:
            done = run_boxed(root, root, command, env={"LANG": "C.UTF-8"}, timeout=_PROBE_SECONDS)
        except subprocess.TimeoutExpired:
            return False
    return done.returncode == 0 and done.stdout.strip() == b"EAFNOSUPPORT"


def _play(frozen: Frozen) -> _Session:
    token = fake_api.DUMMY_PREFIX + secrets.token_hex(8)
    api = fake_api.FakeApi()
    texts = (fake_api.FIRST_TEXT, fake_api.SECOND_TEXT)
    task = replace(load_task(TASKS / "bugfix"), name="preflight", texts=texts)
    with tempfile.TemporaryDirectory(prefix=ROOT_PREFIX) as folder:
        job = Job(
            task,
            ROUTES[0],
            Path(folder).resolve(),
            frozen,
            _NEVER_REACHED,
            token,
            Limits(seconds=_SESSION_SECONDS),
            extra_env={"ANTHROPIC_BASE_URL": "http://127.0.0.1:{port}"},
            network=api.serve,
        )
        outcome = play(job)
        if outcome.end == "stopped":
            raise KeyboardInterrupt
        stream = job.keep / "stream.jsonl"
        lines = list(records(stream.read_bytes())) if stream.exists() else []
        return _Session(outcome, lines, api, measured_cost(job.root), token)


def _plugins_of(line: Mapping[str, object]) -> set[object]:
    plugins = line.get("plugins")
    listed = plugins if isinstance(plugins, list) else []
    return {as_object(plugin).get("name") for plugin in listed}


def _role_file(coven: Path, role: str) -> tuple[str, str]:
    """The model and the effort of `role`, as its file says."""
    text = (coven / "agents" / f"{role}.md").read_text(encoding="utf-8")
    found = [re.search(rf"^{field}: *(\S+)", text, re.MULTILINE) for field in ("model", "effort")]
    model, effort = (match[1] if match else "" for match in found)
    return model, PM_EFFORT if role == fake_api.PM else effort


def _asked_as_its_file_says(session: _Session, coven: Path, role: str) -> bool:
    model, effort = _role_file(coven, role)
    asked = [request for request in session.api.requests if request.role == role]
    # "" is in every name, so a file without a `model:` line would pass with any model
    return bool(model and asked) and all(
        model in request.model and request.effort == effort and request.max_tokens == OUTPUT_BOUND
        for request in asked
    )


def _token_unseen(session: _Session) -> bool:
    """The token reached the API, so the session had it, and each search came back clean."""
    requests = session.api.requests
    logged_in = bool(requests) and all(
        request.authorization == f"Bearer {session.token}" for request in requests
    )
    searches = [
        session.api.results.get(fake_api.scan_call(role), "").strip() for role in fake_api.PROMPTS
    ]
    return logged_in and all(found == fake_api.ABSENT for found in searches)


def _agrees(measured: float | None, total: float | None) -> bool:
    if not measured or not total:
        return False
    return abs(measured - total) <= _COST_TOLERANCE * total


def _session_checks(session: _Session, coven: Path) -> list[Check]:
    outcome, api = session.outcome, session.api
    inits = [
        line
        for line in session.lines
        if line.get("type") == "system" and line.get("subtype") == "init"
    ]
    return [
        Check(
            "the session ended after a DONE for each text",
            outcome.end == "done" and [kind for kind, _ in outcome.messages] == ["DONE", "DONE"],
        ),
        Check(
            f"the permission mode is {PERMISSION_MODE}",
            bool(inits) and all(line.get("permissionMode") == PERMISSION_MODE for line in inits),
        ),
        Check(
            "both plugins loaded",
            bool(inits) and all(_PLUGINS <= _plugins_of(line) for line in inits),
        ),
        *(
            Check(
                f"the {name}'s requests carry its model, effort and output bound",
                _asked_as_its_file_says(session, coven, role),
            )
            for role, name in _ROLES.items()
        ),
        Check(
            "every model has a price",
            bool(api.requests)
            and all(message_cost(request.model, {}) is not None for request in api.requests),
        ),
        Check("Bash found the token in no environment and no file", _token_unseen(session)),
        Check(
            "a file in /tmp was there on the second turn",
            fake_api.TMP_VALUE in api.results.get(fake_api.TMP_CALL, ""),
        ),
        Check(
            "the measured cost agrees with Claude's own total",
            _agrees(session.measured, outcome.settled),
        ),
    ]


def _changed_since(commit: str) -> list[str]:
    """The guarded files that differ from `commit`, uncommitted changes included."""
    return git(REPO, "diff", "--name-only", commit, "--", *GUARDED).split()


def _head() -> str:
    return git(REPO, "rev-parse", "HEAD").strip()


def _record(state: Path, commit: str) -> None:
    """Records that what `commit` holds passed, if the repo still holds just that."""
    if _head() != commit:
        raise Refused("HEAD moved while preflight ran: run it again")
    if changed := git(REPO, "diff", "--name-only", "HEAD").split():
        raise Refused(
            f"uncommitted changes in {', '.join(changed)}, so no commit can stand for what passed:"
            " commit them and run preflight again"
        )
    state.mkdir(parents=True, exist_ok=True)
    record = {"harness_commit": commit}
    (state / RECORD).write_text(json.dumps(record) + "\n", encoding="utf-8")


def run_preflight(state: Path, files: AbstractContextManager[Frozen]) -> list[Check]:
    """The checks, in their order, on the frozen `files`.

    A box that gives a vsock socket fails the first one, and then no session starts. A pass is
    recorded in `state`; an earlier record is dropped first, so a failure leaves none.
    """
    (state / RECORD).unlink(missing_ok=True)
    commit = _head()  # before anything of it runs
    checks = [Check("the box refuses a vsock socket", _refuses_vsock())]
    if checks[0].passed:
        with files as frozen:
            checks += _session_checks(_play(frozen), frozen.coven)
    if all(check.passed for check in checks):
        _record(state, commit)
    return checks


def require_preflight(state: Path) -> None:
    """Refused unless preflight passed on the guarded files as they are now."""
    again = "run preflight again"
    try:
        record = safe_json.loads((state / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"no preflight has passed: {again}") from error
    commit = as_object(record).get("harness_commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40,64}", commit):
        raise Refused(f"the record of the last preflight names no commit: {again}")
    try:
        changed = _changed_since(commit)
    except SetupError as error:
        raise Refused(f"the commit of the last preflight is not here: {again}") from error
    if changed:
        raise Refused(f"{', '.join(changed)} changed since preflight passed: {again}")
