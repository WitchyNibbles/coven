"""The stage types and the tool runner for coven's quality check. Standard library only.

What a project's stages produce, how a tool is run from the project root and what is shown
when it fails. Copied next to `check.py`, which loads it.
"""

from __future__ import annotations

import contextlib
import math
import os
import re
import signal
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, NamedTuple

# The standard's version: the same in every module of it (check.py refuses a mismatch).
STANDARD_VERSION = 7

COVERAGE_FLOOR: int = 80
TAIL_LINES: int = 20


@dataclass(frozen=True)
class Suppression:
    path: Path
    line: int
    text: str
    cell: int | None = None  # the 1-based notebook cell, for .ipynb files


# A stage's tool is stopped after this many seconds; `COVEN_CHECK_STAGE_TIMEOUT` (seconds) replaces it.
STAGE_TIMEOUT_ENV = "COVEN_CHECK_STAGE_TIMEOUT"
DEFAULT_STAGE_TIMEOUT = 3600.0
STAGE_TIMED_OUT = 124  # the exit code `timeout(1)` gives, and the one a stopped tool reports
# The check's own `git` calls end within this many seconds (`ls-files` and `status` on a very large
# tree take a few seconds); `COVEN_CHECK_GIT_TIMEOUT` (seconds) replaces it.
GIT_TIMEOUT_ENV = "COVEN_CHECK_GIT_TIMEOUT"
DEFAULT_GIT_TIMEOUT = 120.0
# After the KILL the leader is gone within a moment; this only bounds a wait that is stuck.
REAP_SECONDS = 5.0

# `COVEN_CHECK_RUNNER` replaces `uv run --frozen`; tools then run as `<runner> <module>`.
RUNNER_ENV = "COVEN_CHECK_RUNNER"
RUNNER_MODULES = {
    "ruff": "ruff",
    "mypy": "mypy",
    "pytest": "pytest",
    "diff-cover": "diff_cover.diff_cover_tool",
}
COVERAGE_PCT = re.compile(r"Coverage:\s*(\d+)%")
NO_COVERED_LINES = "No lines with coverage information"


# Inherited settings that can hide a failing test or move coverage data into the repo.
# Every COVERAGE_* variable goes (COVERAGE_FORCE_CONFIG replaces the config outright); the
# tests stage sets COVERAGE_FILE itself. MYPYPATH adds module search paths to mypy.
SCRUBBED_ENV = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "MYPYPATH")
SCRUBBED_PREFIXES = ("COVERAGE_",)


def runner_override() -> str:
    """The runner prefix from the environment; blank counts as unset."""
    return os.environ.get(RUNNER_ENV, "").strip()


# A TypeScript project has no uv.lock: it runs diff-cover through uvx, pinned to the version
# coven's own uv.lock holds.
UVX_TOOLS = {"diff-cover": "diff-cover==11.0.1"}


def _command(tool: str, *args: str, locked: bool = True) -> list[str]:
    override = runner_override()
    if override:
        return [*override.split(), RUNNER_MODULES[tool], *args]
    if not locked:
        return ["uvx", "--from", UVX_TOOLS[tool], tool, *args]
    return ["uv", "run", "--frozen", tool, *args]


def _seconds_from_env(name: str, default: float) -> float:
    """The environment's positive finite number of seconds; unset or empty keeps `default`.

    Anything else that is not a positive finite number raises ValueError with the refusal's text:
    a typo must not turn the limit off or back to the default without a word. `check.py` refuses
    it as a setup error before any stage runs.
    """
    raw = os.environ.get(name, "")
    if raw == "":
        return default
    try:
        seconds = float(raw)
    except ValueError:
        seconds = math.nan
    if not (math.isfinite(seconds) and seconds > 0):
        shown = raw if raw.isprintable() and '"' not in raw else repr(raw)
        raise ValueError(f"{name}={shown} is not a positive number of seconds")
    return seconds


def stage_timeout() -> float:
    """The seconds a stage's tool may run: `COVEN_CHECK_STAGE_TIMEOUT`, else an hour."""
    return _seconds_from_env(STAGE_TIMEOUT_ENV, DEFAULT_STAGE_TIMEOUT)


def git_timeout() -> float:
    """The seconds one of the check's `git` calls may run: `COVEN_CHECK_GIT_TIMEOUT`, else two minutes."""
    return _seconds_from_env(GIT_TIMEOUT_ENV, DEFAULT_GIT_TIMEOUT)


def timeout_problem() -> str | None:
    """The refusal for a bad timeout setting (the stage's first), or None when both are usable."""
    for setting in (stage_timeout, git_timeout):
        try:
            setting()
        except ValueError as error:
            return str(error)
    return None


def _kill_group(group: int) -> None:
    """KILL every process of the group; a group that is already empty is fine."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)


def _read_back(file: IO[bytes]) -> str:
    file.seek(0)
    return file.read().decode(errors="replace")


class GroupResult(subprocess.CompletedProcess[str]):
    """What `run_group` returns: the finished process, and whether it was stopped at its limit.

    A stopped tool reports `STAGE_TIMED_OUT`, which a tool can also exit with by itself, so
    callers that must tell the two apart read `stopped`, not the exit code.
    """

    def __init__(
        self, command: Sequence[str], returncode: int, stdout: str, stderr: str, *, stopped: bool
    ) -> None:
        super().__init__(list(command), returncode, stdout, stderr)
        self.stopped = stopped


class Limit(NamedTuple):
    """A name and a time limit of its own, for a call that does not use the stage timeout."""

    name: str
    seconds: float


def run_group(
    command: Sequence[str],
    *,
    cwd: str | os.PathLike[str],
    stage: str | Limit,
    env: Mapping[str, str] | None = None,
    input: str | None = None,
) -> GroupResult:
    """Run a stage's tool to its end, or to the stage timeout, and leave nothing of it running.

    This is the no-orphans rule for the check, which runs without the `coven` package: stdin is
    /dev/null (or `input`), the tool leads its own session, it is stopped after `stage_timeout()`,
    and its whole group is killed when the call ends, however it ends (an interrupt included,
    which then propagates). The output goes to temp files, not pipes, so a child the tool left
    running cannot hold the read. A tool that is stopped reports `STAGE_TIMED_OUT` and a last
    stderr line that names `stage`. Raises OSError when the program cannot start. Output is read
    as UTF-8 and never fails on a stray byte.

    A `Limit` as `stage` gives the name and a time limit of its own (a `git` call).
    """
    if isinstance(stage, Limit):
        name, seconds, named = stage.name, stage.seconds, ""
    else:
        name, seconds, named = stage, stage_timeout(), f" ({STAGE_TIMEOUT_ENV})"
    with contextlib.ExitStack() as files:
        out = files.enter_context(tempfile.TemporaryFile())
        err = files.enter_context(tempfile.TemporaryFile())
        stdin: int | IO[bytes] = subprocess.DEVNULL
        if input is not None:
            stdin = files.enter_context(tempfile.TemporaryFile())
            stdin.write(input.encode())
            stdin.flush()
            stdin.seek(0)
        process = subprocess.Popen(
            list(command),
            cwd=cwd,
            env=None if env is None else dict(env),
            stdin=stdin,
            stdout=out,
            stderr=err,
            start_new_session=True,
        )
        stopped = False
        try:
            try:
                process.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                stopped = True
        finally:
            # The members the tool left running. The leader is reaped before this KILL, so its pid
            # could be reused first; closing that needs waitid(WNOWAIT), which macOS lacks, and
            # Linux hands out pids in sequence, so the risk is negligible.
            _kill_group(process.pid)
            # A leader that will not die must not hide the error that brought us here.
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=REAP_SECONDS)
        stdout, stderr = _read_back(out), _read_back(err)
    if stopped:
        note = f"{name}: stopped after {seconds:g} s{named}\n"
        stderr = f"{stderr}\n{note}" if stderr else note
        return GroupResult(command, STAGE_TIMED_OUT, stdout, stderr, stopped=True)
    return GroupResult(command, process.returncode, stdout, stderr, stopped=False)


def run_tool(
    root: Path,
    tool: str,
    *args: str,
    stage: str | None = None,
    extra_env: dict[str, str] | None = None,
    locked: bool = True,
) -> tuple[int, str]:
    """Run a tool from the project root; return its exit code and combined output.

    `locked` tools come from the project's uv.lock (`uv run --frozen`), others through uvx.
    `stage` names the stage in a timeout message; it defaults to the tool.
    """
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in SCRUBBED_ENV and not key.startswith(SCRUBBED_PREFIXES)
    }
    env.update(extra_env or {})
    try:
        done = run_group(
            _command(tool, *args, locked=locked), cwd=root, env=env, stage=stage or tool
        )
    except OSError as error:
        return 127, f"{tool}: {error}"
    return done.returncode, done.stdout + done.stderr


def show_tail(stage: str, output: str) -> None:
    print(f"--- {stage} failed; last {TAIL_LINES} lines of output ---")
    print("\n".join(output.splitlines()[-TAIL_LINES:]))


def changed_line_coverage(
    root: Path, base: str, report: Path, locked: bool = True
) -> tuple[str, bool]:
    code, output = run_tool(
        root,
        "diff-cover",
        str(report),
        f"--compare-branch={base}",
        f"--fail-under={COVERAGE_FLOOR}",
        stage="coverage",
        locked=locked,
    )
    if code != 0:
        show_tail("coverage", output)
    found = COVERAGE_PCT.search(output)
    if found:
        return found.group(1), code == 0
    if code == 0 and NO_COVERED_LINES in output:
        return "n/a", True
    if code == 0:
        show_tail("coverage", output)
    return "fail", False


Outcome = tuple[str, bool]  # a stage's receipt value, and whether it passed


@dataclass(frozen=True)
class Stages:
    """What one project's stages produced."""

    settings: Outcome
    suppressions: tuple[int, bool]
    format: Outcome
    lint: Outcome
    types: Outcome
    tests: Outcome
    coverage: Outcome
    skipped: int = 0

    def passed(self) -> bool:
        flags = (self.settings, self.format, self.lint, self.types, self.tests, self.coverage)
        return self.suppressions[1] and all(ok for _, ok in flags)

    def summary(self) -> str:
        """The project's own stage values, as the receipt names them."""
        return (
            f"settings={self.settings[0]} suppressions={self.suppressions[0]} "
            f"format={self.format[0]} lint={self.lint[0]} types={self.types[0]} "
            f"tests={self.tests[0]} coverage={self.coverage[0]}"
        )


@dataclass(frozen=True)
class Run:
    """What the stages of every project share."""

    repo: Path
    mode: str
    base: str | None  # the commit changed lines are measured from (full mode)
