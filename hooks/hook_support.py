"""What the hooks share: a loader for the modules next to them, a depth-limited JSON reader, a
never-failing failure log and `run_reaped`, the one way a hook starts a process.

Hooks run as `python3 -I <hook>` (through launch.py), which leaves this folder off sys.path, and they are not a
package. Each hook therefore puts this folder on sys.path itself and imports this module by name
at the top, and loads its other siblings (`sibling`) by path, on first use. A missing or broken
sibling then fails only the check that needs it: deny-secrets and pm-permissions deny, and the
log, which is best effort, is skipped.

This module itself is loaded at import time, so a missing or broken one crashes the hook before
its own error handling runs. That is safe only because fail-closed.sh turns any exit but 0 and 2
into a block.
"""

import contextlib
import functools
import importlib.util
import json
import logging
import os
import re
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from itertools import accumulate
from pathlib import Path
from types import ModuleType
from typing import IO

MAX_DEPTH = 512
# After the KILL the leader is gone within a moment; this only bounds a wait that is stuck.
REAP_SECONDS = 5.0
# A string literal, or one bracket; `findall` gives "" for a string. See src/coven/safe_json.py,
# which this copies: a hook runs `python3 -I` from the plugin folder and cannot import coven. The
# closing quote is optional so that a cut-off string cannot make the scan quadratic.
_STRING_OR_BRACKET = re.compile(r'"[^"\\]*(?:\\.?[^"\\]*)*"?|([\[\]{}])', re.DOTALL)
_STEP = {"[": 1, "{": 1, "]": -1, "}": -1}


@functools.cache
def sibling(name: str) -> ModuleType:
    """The module `<name>.py` next to this file, loaded by path and registered as
    `coven_hook_<name>`. Its bytecode is cached in the folder's `__pycache__` like every other
    module of the hooks."""
    path = Path(__file__).resolve().with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"coven_hook_{name}", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def log_failure(hook: str, error: str) -> None:
    """Record a failure of `hook` in its log. The log is best effort: this never raises, so a
    missing or broken hooklog.py cannot change what the hook answers."""
    try:
        sibling("hooklog").log_event(hook, {"error": error})
    except Exception:
        logging.exception("coven %s: could not write the hook log", hook)


def loads(text: str) -> object:
    """`json.loads(text)`, or a ValueError when it nests deeper than MAX_DEPTH. Python 3.12/3.13
    raise RecursionError on deep input and 3.14 decodes it as far as the C stack allows; this
    gives every version the same answer."""
    brackets = "".join(_STRING_OR_BRACKET.findall(text))
    if max(accumulate(map(_STEP.__getitem__, brackets)), default=0) > MAX_DEPTH:
        raise ValueError(f"JSON nested deeper than {MAX_DEPTH} levels")
    return json.loads(text)


def _kill_group(group: int) -> None:
    """KILL every process of the group; a group that is already empty is fine."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signal.SIGKILL)


def _read_back(file: IO[bytes]) -> bytes:
    file.seek(0)
    return file.read()


def _text(data: bytes | str | None) -> str:
    return data.decode(errors="replace") if isinstance(data, bytes) else data or ""


def run_reaped_bytes(
    argv: Sequence[str],
    *,
    timeout: float,
    input: bytes | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run `argv` to its end, or to `timeout`, and leave no process of its group behind.

    The same as `run_reaped`, for a caller that needs the output as the bytes the process wrote
    (a git blob). stdin is /dev/null, or `input`; the process leads its own session; the output
    goes to temp files, so a member that outlives the leader and keeps a pipe open cannot hold the
    read for the whole of its life. A timeout raises `subprocess.TimeoutExpired` with the output
    so far, after the group is killed. Keep this in step with `coven.proc.run_reaped`: the hooks
    cannot import it, and `tests/test_proc.py` runs both on the same cases. A third copy is the
    `git` call of `memory_pre_commit.py`, which is installed alone into a store and cannot import
    this module; keep it in step too (its cases are in `tests/memory/test_pre_commit.py`).
    """
    with contextlib.ExitStack() as files:
        out = files.enter_context(tempfile.TemporaryFile())
        err = files.enter_context(tempfile.TemporaryFile())
        stdin: int | IO[bytes] = subprocess.DEVNULL
        if input is not None:
            stdin = files.enter_context(tempfile.TemporaryFile())
            stdin.write(input)
            stdin.flush()
            stdin.seek(0)
        process = subprocess.Popen(
            list(argv),
            stdin=stdin,
            stdout=out,
            stderr=err,
            cwd=cwd,
            env=None if env is None else dict(env),
            start_new_session=True,
        )
        try:
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_group(process.pid)
                raise subprocess.TimeoutExpired(
                    list(argv), timeout, output=_read_back(out), stderr=_read_back(err)
                ) from None
        finally:
            # The members the leader left running. The leader is reaped before this KILL, so its pid
            # could be reused first; closing that needs waitid(WNOWAIT), which macOS lacks, and
            # Linux hands out pids in sequence, so the risk is negligible.
            _kill_group(process.pid)
            # A leader that will not die must not hide the error that brought us here.
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=REAP_SECONDS)
        return subprocess.CompletedProcess(
            list(argv), process.returncode, _read_back(out), _read_back(err)
        )


def run_reaped(
    argv: Sequence[str],
    *,
    timeout: float,
    input: str | None = None,
    cwd: str | os.PathLike[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """`run_reaped_bytes` with `input` and the output as text: read as UTF-8, and never failing on
    a stray byte."""
    try:
        done = run_reaped_bytes(
            argv,
            timeout=timeout,
            input=None if input is None else input.encode(),
            cwd=cwd,
            env=env,
        )
    except subprocess.TimeoutExpired as expired:
        raise subprocess.TimeoutExpired(
            expired.cmd, expired.timeout, output=_text(expired.output), stderr=_text(expired.stderr)
        ) from None
    return subprocess.CompletedProcess(
        done.args, done.returncode, _text(done.stdout), _text(done.stderr)
    )
