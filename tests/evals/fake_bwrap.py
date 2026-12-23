#!/usr/bin/python3
"""Stands in for `bwrap` in tests, under that name first on PATH. It isolates nothing.

It takes the options the pilot box passes and refuses any other, and a run without `--seccomp`. It
links each read-only source to its place under the box's root, writes each `--ro-bind-data` there,
runs the command after `--`, and kills every descendant when the command ends, when TERM comes, or
(with `--die-with-parent`) when its parent dies. It runs itself and the command under the filter, and
keeps a copy of the program beside itself, as `seccomp-<pid>`, for a test to read.
"""

import contextlib
import ctypes
import os
import signal
import subprocess
import sys
from pathlib import Path
from types import FrameType

PR_SET_PDEATHSIG = 1
PR_SET_SECCOMP, SECCOMP_MODE_FILTER = 22, 2
PR_SET_NO_NEW_PRIVS = 38  # without it, only root may set a filter
PR_SET_CHILD_SUBREAPER = 36
# How many values each option takes.
OPTIONS = {
    "--unshare-all": 0,
    "--unshare-user": 0,
    "--disable-userns": 0,
    "--seccomp": 1,
    "--ro-bind-data": 2,
    "--remount-ro": 1,
    "--die-with-parent": 0,
    "--new-session": 0,
    "--hostname": 1,
    "--ro-bind": 2,
    "--bind": 2,
    "--symlink": 2,
    "--proc": 1,
    "--dev": 1,
    "--chdir": 1,
}


class Terminated(Exception):
    """TERM came, or the parent died."""


class FilterProgram(ctypes.Structure):
    """`struct sock_fprog`: how many instructions, and where they are."""

    _fields_ = [("length", ctypes.c_ushort), ("instructions", ctypes.c_void_p)]


def apply_filter(program: bytes) -> None:
    """Put this process, and what it starts, under `program`."""
    libc = ctypes.CDLL(None, use_errno=True)
    held = ctypes.create_string_buffer(program, len(program))
    described = FilterProgram(len(program) // 8, ctypes.cast(held, ctypes.c_void_p))
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) or libc.prctl(
        PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(described), 0, 0
    ):
        raise OSError(ctypes.get_errno(), "fake bwrap: the kernel refused the filter")


def parse(argv: list[str]) -> tuple[list[tuple[str, list[str]]], list[str]]:
    """The options with their values, and the command after `--`."""
    options = []
    rest = list(argv)
    while (name := rest.pop(0)) != "--":
        if name not in OPTIONS:
            sys.exit(f"fake bwrap: unknown option {name}")
        options.append((name, rest[: OPTIONS[name]]))
        del rest[: OPTIONS[name]]
    return options, rest


def take(descriptor: str) -> bytes:
    """What the descriptor holds; it is closed then, as bwrap closes it."""
    with open(int(descriptor), "rb") as data:
        return data.read()


def take_filter(options: list[tuple[str, list[str]]]) -> bytes:
    filters = [values[0] for name, values in options if name == "--seccomp"]
    if not filters:
        sys.exit("fake bwrap: no --seccomp filter, so nothing runs")
    program = take(filters[0])
    if not program or len(program) % 8:
        sys.exit("fake bwrap: the --seccomp filter is no program")
    Path(__file__).with_name(f"seccomp-{os.getpid()}").write_bytes(program)
    return program


def fill_places(options: list[tuple[str, list[str]]]) -> list[Path]:
    """Put each read-only source and copy at its place under the root; the files made."""
    roots = [
        Path(values[1]) for name, values in options if name == "--bind" and values[0] == values[1]
    ]
    made = []
    for name, values in options:
        if name not in ("--ro-bind", "--ro-bind-data"):
            continue
        source, place = values[0], Path(values[1])
        if not any(place.is_relative_to(root) for root in roots):
            continue
        if name == "--ro-bind":
            place.symlink_to(source)
        else:
            place.write_bytes(take(source))
        made.append(place)
    return made


def children() -> list[int]:
    found = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with contextlib.suppress(OSError):
            fields = stat.read_text().rpartition(")")[2].split()
            if int(fields[1]) == os.getpid():
                found.append(int(stat.parent.name))
    return found


def kill_descendants() -> None:
    """As a subreaper, the orphans of a killed child become children here: go on until none is."""
    while found := children():
        for pid in found:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        for pid in found:
            with contextlib.suppress(ChildProcessError):
                os.waitpid(pid, 0)


def terminate(signum: int, frame: FrameType | None) -> None:
    raise Terminated


def run(options: list[tuple[str, list[str]]], command: list[str], program: bytes) -> int:
    names = {name for name, _ in options}
    cwd = next((values[0] for name, values in options if name == "--chdir"), None)
    libc = ctypes.CDLL(None, use_errno=True)
    parent = os.getppid()
    libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    signal.signal(signal.SIGTERM, terminate)
    made: list[Path] = []
    try:
        if "--die-with-parent" in names:
            libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
            if os.getppid() != parent:
                return 128 + signal.SIGTERM
        made = fill_places(options)
        apply_filter(program)  # to this process too: bwrap's own first process runs under it
        # bwrap hands on every descriptor it got and did not read itself
        code = subprocess.Popen(
            command, cwd=cwd, close_fds=False, start_new_session="--new-session" in names
        ).wait()
        return code if code >= 0 else 128 - code
    except Terminated:
        return 128 + signal.SIGTERM
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        kill_descendants()
        for path in made:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    given, after = parse(sys.argv[1:])
    sys.exit(run(given, after, take_filter(given)))
