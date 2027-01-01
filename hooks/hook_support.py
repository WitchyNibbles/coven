"""What the hooks share: a loader for the modules next to them, a depth-limited JSON reader, a
never-failing failure log, the sentences that say what a refusal is about and `run_reaped`, the one
way a hook starts a process.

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
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from itertools import accumulate
from pathlib import Path
from types import FrameType, ModuleType
from typing import IO

MAX_DEPTH = 512
# After the KILL the leader is gone within a moment; this only bounds a wait that is stuck.
REAP_SECONDS = 5.0
# What a group gets to end on TERM, when its parent is signalled, before the KILL.
SIGNAL_GRACE = 0.2
PARENT_SIGNALS: tuple[int, ...] = (signal.SIGTERM, signal.SIGHUP)
# A string literal, or one bracket; `findall` gives "" for a string. See src/coven/safe_json.py,
# which this copies: a hook runs `python3 -I` from the plugin folder and cannot import coven. The
# closing quote is optional so that a cut-off string cannot make the scan quadratic.
_STRING_OR_BRACKET = re.compile(r'"[^"\\]*(?:\\.?[^"\\]*)*"?|([\[\]{}])', re.DOTALL)
_STEP = {"[": 1, "{": 1, "]": -1, "}": -1}

# The last sentence of every refusal of prod-guard and pm-permissions: whether it is about the action
# or about the form of the command. agents/project-manager.md quotes the first and the last.
ABOUT_THE_ACTION = "This is about the action: do not reword or reroute it; send it to the GM."
# The same for a session with no role: the GM's own or the user's, which has no GM to send it to.
ABOUT_THE_ACTION_NO_ROLE = (
    "This is about the action: do not reword or reroute it; it is for the user to decide."
)
# A protected place: the guard cannot tell a command that reaches it from one whose text only looks so.
ABOUT_A_PLACE = (
    "This is about the action: send it to the GM. Only a read with the Read tool, or a command that"
    " neither reads nor writes that place, may take the way this message shows."
)
ABOUT_THE_FORM = "This is about the form: take the way this message shows, once."
# What may cause a refusal to be anything but plainly about the action.
PLACE = "place"
UNREAD = "unread"
FOLDER = "folder"
MIXED = "mixed"
# The whole list of what is about the form. An entry belongs here only when the message shows a way to
# the same effect, and tests/hooks/test_refusal_kind.py hands that way to the hook. A hook gives one of
# these only when nothing else in the call is refused; in doubt it gives none.
FORM_KINDS = {
    UNREAD: "a character, operator or word the hook does not read",
    FOLDER: "a `cd` or folder the hook cannot follow",
    MIXED: "a push or other checked command that may run on its own, on one line with others",
}


def with_kind(message: str, cause: str | None = None, *, has_gm: bool = True) -> str:
    """A refusal with the sentence of its kind at the end. A cause that is not known here, or none,
    is about the action. `has_gm` is False for a session with no role."""
    if cause in FORM_KINDS:
        sentence = ABOUT_THE_FORM
    elif cause == PLACE:
        sentence = ABOUT_A_PLACE
    else:
        sentence = ABOUT_THE_ACTION if has_gm else ABOUT_THE_ACTION_NO_ROLE
    return f"{message.removesuffix('.')}. {sentence}"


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


type Handler = Callable[[int, FrameType | None], object] | int | None


def _kill_group(group: int, signum: int = signal.SIGKILL) -> None:
    """Send `signum` (KILL) to every process of the group; a group that is already empty is fine."""
    with contextlib.suppress(ProcessLookupError):
        os.killpg(group, signum)


class GroupGuard:
    """What `signals_end_group` yields: the handlers it installed, and the group they kill.

    A group's own session keeps it out of the signals sent to its parent's group, so a hook killed
    by TERM or HUP would leave it running. `arm` names the group once it exists; a signal that came
    before that is dealt with at `arm`, or at the end of the guard if the group never started. A
    copy of `coven.proc.GroupGuard`: keep them in step (`tests/test_parent_signal.py` runs both).
    """

    def __init__(self, previous: Mapping[int, Handler]) -> None:
        self._previous = previous
        self._group: int | None = None
        self._early: tuple[int, FrameType | None] | None = None

    def arm(self, group: int) -> None:
        self._group = group
        self.release()

    def release(self) -> None:
        """Deal with a signal that came before there was a group; once, whatever is installed."""
        early, self._early = self._early, None
        if early is not None:
            self._act(early[0], early[1])

    def handler(self, signum: int, frame: FrameType | None) -> None:
        if self._group is None:
            self._early = (signum, frame)
        else:
            self._act(signum, frame)

    def _act(self, signum: int, frame: FrameType | None) -> None:
        previous = self._previous[signum]
        if previous is signal.SIG_IGN:
            return
        if self._group is not None:
            _kill_group(self._group, signal.SIGTERM)
            time.sleep(SIGNAL_GRACE)
            _kill_group(self._group)
        if callable(previous):
            previous(signum, frame)
        else:  # the default action: this process dies by the signal, as it would have
            signal.signal(signum, signal.SIG_DFL)
            os.kill(os.getpid(), signum)


@contextlib.contextmanager
def signals_end_group() -> Iterator[GroupGuard]:
    """While inside, a TERM or HUP to this process kills the group the guard is armed with.

    Then it does what this process would have done without the handler: dies by the signal (the
    default), calls the Python handler that was there, or carries on when the signal was ignored.
    The previous handlers are back on the way out. Only the main thread can install a handler; in
    another thread this guards nothing.
    """
    if threading.current_thread() is not threading.main_thread():
        yield GroupGuard({})
        return
    previous: dict[int, Handler] = {sig: signal.getsignal(sig) for sig in PARENT_SIGNALS}
    guard = GroupGuard(previous)
    for sig in PARENT_SIGNALS:
        signal.signal(sig, guard.handler)
    try:
        yield guard
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)
        guard.release()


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
        guard = files.enter_context(signals_end_group())
        process = subprocess.Popen(
            list(argv),
            stdin=stdin,
            stdout=out,
            stderr=err,
            cwd=cwd,
            env=None if env is None else dict(env),
            start_new_session=True,
        )
        guard.arm(process.pid)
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
