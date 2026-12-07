"""Every process the CLI starts ends with the call that started it.

On 2026-12-07 about 24,000 orphaned processes filled a machine's process table. The rule that
keeps coven from leaving one: a process gets stdin from /dev/null (or the input the caller writes),
runs in its own session, has a timeout, and the whole group is killed when the call ends, however
it ends. `run_reaped` is that rule for a command that is waited for. `start_group` and `stop_group`
are the same rule for a server the caller keeps for a while.

The CLI is not a child subreaper: it must not adopt the user's orphans. A member that leaves its
group on purpose (`setsid`, `nohup`) is beyond this module.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from typing import IO, Any, Final

# After the KILL the leader is gone within a moment; this only bounds a wait that is stuck.
REAP_SECONDS: Final = 5.0


def signal_group(group: int, signum: int = signal.SIGKILL) -> None:
    """Send `signum` to every process of the group; a group that is already empty is fine."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signum)


def start_group(argv: Sequence[str], **popen_kwargs: Any) -> subprocess.Popen[Any]:
    """Start `argv` as leader of its own session: its pid is the id of its group.

    stdin is /dev/null unless the caller passes one. The caller owns the process and ends it with
    `stop_group`.
    """
    options = {"stdin": subprocess.DEVNULL, **popen_kwargs, "start_new_session": True}
    return subprocess.Popen(list(argv), **options)


def stop_group(process: subprocess.Popen[Any], grace: float) -> int:
    """TERM the group, wait `grace` seconds, KILL the group and reap the leader; its exit code.

    The KILL always follows: a member that ignores TERM, or that outlives a leader that obeyed it,
    must not stay. An interrupt while waiting still kills the group before it propagates.
    """
    group = process.pid
    try:
        signal_group(group, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=grace)
    finally:
        signal_group(group)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=REAP_SECONDS)
    if process.returncode is None:
        raise subprocess.TimeoutExpired(process.args, REAP_SECONDS)
    return process.returncode


def read_back(file: IO[bytes]) -> str:
    file.seek(0)
    return file.read().decode(errors="replace")


def run_reaped(
    argv: Sequence[str],
    *,
    timeout: float,
    input: str | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `argv` to its end, or to `timeout`, and leave no process of its group behind.

    stdin is /dev/null, or `input`. The output goes to temp files, not pipes: a member that
    outlives the leader and keeps a pipe open would hold a read for the whole of its life. A
    timeout raises `subprocess.TimeoutExpired` with the output so far, after the group is killed.
    The output is read as UTF-8 and never fails on a stray byte.
    """
    with contextlib.ExitStack() as files:
        out = files.enter_context(tempfile.TemporaryFile())
        err = files.enter_context(tempfile.TemporaryFile())
        stdin: int | IO[bytes] = subprocess.DEVNULL
        if input is not None:
            stdin = files.enter_context(tempfile.TemporaryFile())
            stdin.write(input.encode())
            stdin.flush()
            stdin.seek(0)
        process = start_group(
            argv,
            stdin=stdin,
            stdout=out,
            stderr=err,
            cwd=cwd,
            env=None if env is None else dict(env),
        )
        try:
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                signal_group(process.pid)
                raise subprocess.TimeoutExpired(
                    list(argv), timeout, output=read_back(out), stderr=read_back(err)
                ) from None
        finally:
            # The members the leader left running. The leader is reaped before this KILL, so its pid
            # could be reused first; closing that needs waitid(WNOWAIT), which macOS lacks, and
            # Linux hands out pids in sequence, so the risk is negligible.
            signal_group(process.pid)
            # A leader that will not die must not hide the error that brought us here.
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=REAP_SECONDS)
        return subprocess.CompletedProcess(
            list(argv), process.returncode, read_back(out), read_back(err)
        )
