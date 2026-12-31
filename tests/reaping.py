"""A test, or an agent proving a line, starts a process: this makes sure it ends.

On 2026-12-07 about 24,000 `bash`, `sh` and `cat` processes from probes of generated shell lines
filled the process table. A process-substitution child waits on a stdin that never closes, and a
`&` job outlives the shell that started it. The rule here is the one every spawn of coven follows:

1. stdin is `/dev/null`, or the input the caller writes;
2. the process runs in its own session, so its own process group;
3. it has a timeout;
4. when the call ends (success, failure, timeout, interrupt) the whole group is killed;
5. what still escaped (`setsid`, `nohup`) is a child of this process, which is a Linux child
   subreaper, and `sweep` kills and reaps it.

`bash_proof(lines)` is the one way to run generated lines in real bash. As a script, it serves an
agent that proves a hole of a guard:

    python3 tests/reaping.py prove lines.json    # a JSON list of lines in, a JSON list out

The pytest session check (`check_session`, bound by `tests/orphans.py` in every conftest) fails a
run that ends with a process still alive that the run started. This module imports no test
framework.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import dataclasses
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, Any

PR_SET_CHILD_SUBREAPER = 36
# Killing an adopted child hands its own children to us: each round can find new ones.
MAX_ROUNDS = 50
REAP_SECONDS = 5.0
# A process that was just killed shows as running until the kernel has made it a zombie.
DYING_SECONDS = 0.2


@dataclasses.dataclass(frozen=True)
class BashRun:
    """One line run in real bash. `returncode` is None and `timed_out` True when it was killed."""

    line: str
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool


def become_subreaper() -> bool:
    """Make this process adopt the descendants whose parents die. False off Linux or on failure."""
    if sys.platform != "linux":
        return False
    libc = ctypes.CDLL(None, use_errno=True)
    return bool(libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0)


def children() -> dict[int, str]:
    """Every child of this process, the dead ones not yet waited for included: pid to state.

    /proc is read as bytes: any process may name itself with bytes that are not UTF-8
    (`prctl(PR_SET_NAME)`), and one odd name must not stop the reaper. It is listed with
    `os.listdir`: `Path.iterdir` uses `os.scandir`, which shows a hook test the made-up processes
    of `machine.py`.
    """
    found: dict[int, str] = {}
    me = os.getpid()
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            stat = Path(f"/proc/{name}/stat").read_bytes()
            # The command is in parentheses and may hold anything: read after the last one.
            state, parent = stat.rpartition(b")")[2].split()[:2]
            if int(parent) == me:
                found[int(name)] = state.decode()
        except (OSError, ValueError):
            continue  # it ended while we looked, or it is not a process we can read
    return found


def adopted() -> list[int]:
    """The live children of this process: the ones it started and the ones it adopted."""
    return sorted(pid for pid, state in children().items() if state not in {"Z", "X"})


def command_line(pid: int) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode(errors="replace").strip()


def reap(pid: int) -> bool:
    """Wait for a child that was killed, or is already dead, without hanging on it.

    False, with a line on stderr, when it is still there after `REAP_SECONDS`.
    """
    deadline = time.monotonic() + REAP_SECONDS
    while time.monotonic() < deadline:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return True  # someone else waited for it
        if done:
            return True
        time.sleep(0.005)
    print(f"reaping: gave up waiting for pid {pid} after {REAP_SECONDS} s", file=sys.stderr)
    return False


def sweep(
    known: set[int] | frozenset[int] = frozenset(), *, seen: dict[int, str] | None = None
) -> list[int]:
    """Kill and reap the children of this process that are not in `known`, until none is left.

    Returns the pids it killed. `seen`, when given, receives each one's command line, read before
    the kill. A pass takes the children; the ones their death re-parents to us come in the next.
    """
    killed: list[int] = []
    for _ in range(MAX_ROUNDS):
        found = {pid: state for pid, state in children().items() if pid not in known}
        if not found:
            break
        for pid, state in found.items():
            if state not in {"Z", "X"}:
                if seen is not None:
                    seen[pid] = command_line(pid)
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
                killed.append(pid)
            reap(pid)
    return killed


def alive(pid: int) -> bool:
    """Whether `pid` still runs. A zombie is dead: the test session reaps the ones it adopted."""
    try:
        state = Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")[2].split()[0]
    except (OSError, IndexError):
        return False
    return state not in {b"Z", b"X"}


def wait_until_dead(pid: int, seconds: float = 2.0) -> bool:
    """KILL is asynchronous: a dead pid shows within a moment, not in the same instant."""
    deadline = time.monotonic() + seconds
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.01)
    return not alive(pid)


def let_the_dying_finish(known: set[int] | frozenset[int]) -> None:
    """Wait up to `DYING_SECONDS` for the children that are not `known` to be dead or zombies."""
    deadline = time.monotonic() + DYING_SECONDS
    while time.monotonic() < deadline:
        if all(state in {"Z", "X"} for pid, state in children().items() if pid not in known):
            return
        time.sleep(0.005)


def check_session(known: set[int] | frozenset[int]) -> str:
    """Sweep at the end of a session: empty when nothing was left, else what was killed.

    A child that a runner has just killed may not be a zombie yet; it is not a leak, so the sweep
    waits a moment for it first.
    """
    let_the_dying_finish(known)
    seen: dict[int, str] = {}
    killed = sweep(known, seen=seen)
    if not killed:
        return ""
    lines = [f"{pid}: {seen.get(pid) or '(started while the sweep ran)'}" for pid in killed]
    return "the test session left processes alive, now killed:\n" + "\n".join(lines)


def kill_group(pgid: int) -> None:
    """KILL every process of the group; a group that is already empty is fine."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)


def read_back(file: Any) -> str:
    file.seek(0)
    return str(file.read().decode(errors="replace"))


def run_reaped(
    argv: Sequence[str],
    *,
    timeout: float,
    input: str | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `argv` with stdin from /dev/null (or `input`), in its own session, under `timeout`.

    The group is killed when the call ends however it ends, and what escaped it is swept. A
    timeout raises `subprocess.TimeoutExpired` with the output so far. The output goes to files,
    not pipes: a member that outlives the leader and holds a pipe would keep us waiting for EOF.
    """
    become_subreaper()
    before = set(children())
    with contextlib.ExitStack() as files:
        out = files.enter_context(tempfile.TemporaryFile())
        err = files.enter_context(tempfile.TemporaryFile())
        stdin: int | IO[bytes] = subprocess.DEVNULL
        if input is not None:
            stdin = files.enter_context(tempfile.TemporaryFile())
            stdin.write(input.encode())
            stdin.flush()
            stdin.seek(0)
        proc = subprocess.Popen(
            list(argv),
            stdin=stdin,
            stdout=out,
            stderr=err,
            cwd=cwd,
            env=None if env is None else dict(env),
            start_new_session=True,
        )
        group = proc.pid
        try:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(group)
                raise subprocess.TimeoutExpired(
                    list(argv), timeout, output=read_back(out), stderr=read_back(err)
                ) from None
        finally:
            kill_group(group)
            # A leader that will not die must not hide the error that brought us here.
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=REAP_SECONDS)
            sweep(before)  # takes the leader too when the wait above gave up
            proc.poll()  # so the Popen knows it is gone
        return subprocess.CompletedProcess(
            list(argv), proc.returncode, read_back(out), read_back(err)
        )


def bash_proof(
    lines: list[str],
    *,
    timeout: float = 5.0,
    env: Mapping[str, str] | None = None,
    cwd: str | os.PathLike[str] | None = None,
) -> list[BashRun]:
    """Run each line in `bash --noprofile --norc -c`, reaped: none of them leaves a process."""
    runs = []
    for line in lines:
        argv = ["bash", "--noprofile", "--norc", "-c", line]
        try:
            done = run_reaped(argv, timeout=timeout, env=env, cwd=cwd)
        except subprocess.TimeoutExpired as expired:
            runs.append(BashRun(line, None, expired.output or "", expired.stderr or "", True))
        else:
            runs.append(BashRun(line, done.returncode, done.stdout, done.stderr, False))
    return runs


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run generated shell lines in real bash, reaped.")
    commands = parser.add_subparsers(dest="command", required=True)
    prove = commands.add_parser("prove", help="run a JSON list of lines, print a JSON list of runs")
    prove.add_argument("file", type=Path)
    prove.add_argument("--timeout", type=float, default=5.0)
    arguments = parser.parse_args(argv)
    lines = json.loads(arguments.file.read_text())
    become_subreaper()
    runs = bash_proof(lines, timeout=arguments.timeout)
    print(json.dumps([dataclasses.asdict(run) for run in runs]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
