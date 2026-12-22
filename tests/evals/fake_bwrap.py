#!/usr/bin/python3
"""Stands in for `bwrap` in tests, under that name first on PATH. It isolates nothing.

It takes the options the pilot box passes and refuses any other. It links each read-only source to
its place under the box's root, runs the command after `--`, and kills every descendant when the
command ends, when TERM comes, or (with `--die-with-parent`) when its parent dies.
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
PR_SET_CHILD_SUBREAPER = 36
# How many values each option takes.
OPTIONS = {
    "--unshare-all": 0,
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


def link_read_only(options: list[tuple[str, list[str]]]) -> list[Path]:
    """Put a link to each read-only source at its place under the root; the links made."""
    roots = [
        Path(values[1]) for name, values in options if name == "--bind" and values[0] == values[1]
    ]
    links = []
    for name, values in options:
        if name != "--ro-bind" or not any(Path(values[1]).is_relative_to(root) for root in roots):
            continue
        source, place = values
        Path(place).parent.mkdir(parents=True, exist_ok=True)
        Path(place).symlink_to(source)
        links.append(Path(place))
    return links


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


def run(options: list[tuple[str, list[str]]], command: list[str]) -> int:
    names = {name for name, _ in options}
    cwd = next((values[0] for name, values in options if name == "--chdir"), None)
    libc = ctypes.CDLL(None, use_errno=True)
    parent = os.getppid()
    libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    signal.signal(signal.SIGTERM, terminate)
    links: list[Path] = []
    try:
        if "--die-with-parent" in names:
            libc.prctl(PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
            if os.getppid() != parent:
                return 128 + signal.SIGTERM
        links = link_read_only(options)
        code = subprocess.Popen(command, cwd=cwd, start_new_session="--new-session" in names).wait()
        return code if code >= 0 else 128 - code
    except Terminated:
        return 128 + signal.SIGTERM
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        kill_descendants()
        for link in links:
            link.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(run(*parse(sys.argv[1:])))
