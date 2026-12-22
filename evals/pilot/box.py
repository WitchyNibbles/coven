"""The box an agent session runs in, and the one door through which it reaches the model API.

The box is bubblewrap: every namespace fresh, so no IP network but loopback, and a file system made
of the system's programs, the caller's root and the sources the caller names. A seccomp filter goes
with it, because a network namespace does not hold every kind of socket: `AF_VSOCK` leads from a
virtual machine to its host, and WSL2 serves the Windows files over it. So only unix, IP and netlink
sockets can be made. There is no way to run without the box or without the filter.

The root is the one place a boxed command can write, and it stays from one box to the next. So
nothing a box left there is followed on the way to the next one: a symbolic link where a mount goes
is refused, and the user files are written anew. Inside a box, no folder above a mount can be moved
away to put another in its place: the places are right under the root, the box's own folders are
read-only, and the folders between /tmp and a root under it are mounts themselves.

`--die-with-parent` follows the thread that started the box, not the process, so only the main
thread may start one. A caller that starts the argv itself starts it on the thread that built it.
"""

from __future__ import annotations

import contextlib
import errno
import os
import platform
import select
import shutil
import socket
import socketserver
import struct
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Final, NotRequired, TypedDict, Unpack

from coven.proc import start_group, stop_group
from pilot import forward

API: Final = "api.anthropic.com:443"
FORWARDER: Final = Path(forward.__file__)
PYTHON: Final = "/usr/bin/python3"  # the system's: the box shows /usr and no virtualenv
# What the box's /tmp is called inside it: a mount in the box's own namespace, not the host's.
BOX_TMP: Final = Path("/", "tmp")
SYSTEM: Final = (
    *("--ro-bind", "/usr", "/usr"),
    *("--symlink", "usr/bin", "/bin"),
    *("--symlink", "usr/lib", "/lib"),
    *("--symlink", "usr/lib64", "/lib64"),
    *("--symlink", "usr/sbin", "/sbin"),
    *("--ro-bind", "/etc/ssl", "/etc/ssl"),
    *("--ro-bind", "/etc/alternatives", "/etc/alternatives"),
    *("--proc", "/proc"),
    *("--dev", "/dev"),
)
# What the box gets to end on TERM. bwrap ends at once, and the kernel ends everything inside it.
STOP_GRACE: Final = 5.0
# A request head past this, or silent for this long, is nobody's CONNECT.
HEAD_BYTES: Final = 8192
HEAD_SECONDS: Final = 30.0
TARGET_LIMIT: Final = 200

# The filter, as linux/filter.h, seccomp.h and audit.h name it. Its numbers are those of x86_64.
MACHINE: Final = "x86_64"
AUDIT_ARCH_X86_64: Final = 0xC000003E
X32_SYSCALL_BIT: Final = 0x40000000
SYS_SOCKET: Final = 41
SYS_IO_URING_SETUP: Final = 425
FAMILIES: Final = (socket.AF_UNIX, socket.AF_INET, socket.AF_INET6, socket.AF_NETLINK)
LOAD: Final = 0x20  # a word of seccomp_data
IF_EQUAL: Final = 0x15
IF_AT_LEAST: Final = 0x35
RETURN: Final = 0x06
NUMBER_AT: Final = 0
ARCH_AT: Final = 4
FIRST_ARGUMENT_AT: Final = 16  # its low 32 bits, which are all the kernel takes of a family
ALLOW: Final = 0x7FFF0000
FAIL_WITH: Final = 0x00050000  # plus the errno the call returns
KILL_PROCESS: Final = 0x80000000


class BoxError(Exception):
    """No box can be made: the message says why."""


# The filter


def _step(code: int, value: int, then: int = 0, otherwise: int = 0) -> bytes:
    """One BPF instruction; `then` and `otherwise` are how many to jump over."""
    return struct.pack("<HBBI", code, then, otherwise, value)


def _filter() -> bytes:
    """The seccomp program of every process in the box."""
    families = [
        _step(IF_EQUAL, family, then=len(FAMILIES) - at) for at, family in enumerate(FAMILIES)
    ]
    return b"".join(
        [
            _step(LOAD, ARCH_AT),
            _step(IF_EQUAL, AUDIT_ARCH_X86_64, then=1),
            _step(RETURN, KILL_PROCESS),  # another architecture numbers its calls differently
            _step(LOAD, NUMBER_AT),
            _step(IF_AT_LEAST, X32_SYSCALL_BIT, otherwise=1),
            _step(RETURN, FAIL_WITH | errno.ENOSYS),
            _step(IF_EQUAL, SYS_IO_URING_SETUP, otherwise=1),
            _step(RETURN, FAIL_WITH | errno.ENOSYS),  # a ring opens sockets past the filter
            _step(IF_EQUAL, SYS_SOCKET, then=1),
            _step(RETURN, ALLOW),
            _step(LOAD, FIRST_ARGUMENT_AT),
            *families,
            _step(RETURN, FAIL_WITH | errno.EAFNOSUPPORT),
            _step(RETURN, ALLOW),
        ]
    )


# The box


@dataclass(frozen=True)
class Boxed:
    """How to start one box: once, with `pass_fds`, inside the `box_argv` block that made it."""

    argv: list[str]
    pass_fds: tuple[int, ...]  # what bwrap reads and closes before the command starts


def _refuse_links(base: Path, path: Path) -> None:
    """Refuse a symbolic link anywhere below `base` on the way to `path`."""
    step = base
    for part in path.relative_to(base).parts:
        step /= part
        if step.is_symlink():
            raise BoxError(f"{step} is a symbolic link: the box does not mount through one")


def _own_dir(root: Path, path: Path) -> Path:
    _refuse_links(root, path)
    path.mkdir(exist_ok=True)
    return path


def _write_users(root: Path) -> tuple[Path, Path]:
    """The box's passwd and group files: one invented user with this uid, and nobody else."""
    etc = _own_dir(root, root / "etc")
    texts = {
        "passwd": f"pilot:x:{os.getuid()}:{os.getgid()}:Pilot:{root}:/bin/sh\n",
        "group": f"pilot:x:{os.getgid()}:\n",
    }
    for name, text in texts.items():
        (etc / name).unlink(missing_ok=True)  # a link or a pipe there is removed, not opened
        with (etc / name).open("x", encoding="utf-8") as file:
            file.write(text)
    return etc / "passwd", etc / "group"


def _place(root: Path, place: Path) -> Path:
    """`place` as a mount point, which has to lie right under the root."""
    if place.parent != root or place.name == "..":
        raise BoxError(f"{place} is not a place right under the root {root}")
    _refuse_links(root, place)
    return place


def _pins(root: Path, tmp: Path) -> list[str]:
    """Binds that make each folder between /tmp and a root under it a mount, which stays put."""
    if not root.is_relative_to(BOX_TMP):
        return []
    below = root.relative_to(BOX_TMP)  # the root's mount point is then inside the root's own tmp
    _refuse_links(tmp, tmp / below)
    words: list[str] = []
    for folder in reversed(below.parents[:-1]):
        (tmp / folder).mkdir(exist_ok=True)
        words += ["--bind", str(tmp / folder), str(BOX_TMP / folder)]
    return words


def _handed_over(files: contextlib.ExitStack, data: bytes) -> int:
    """A descriptor that holds `data` for bwrap to read, in a nameless file `files` closes."""
    file = files.enter_context(tempfile.TemporaryFile())
    file.write(data)
    file.seek(0)
    return file.fileno()


def _boxed(
    files: contextlib.ExitStack,
    root: Path,
    read_only: Mapping[Path, Path],
) -> Boxed:
    """The box of `root` up to the command; it makes what is mounted from the root."""
    tmp = _own_dir(root, root / "tmp")
    passwd, group = _write_users(root)
    pins = _pins(root, tmp)
    program = _handed_over(files, _filter())
    held = [program]
    named: list[str] = []
    for source, place in read_only.items():
        at = str(_place(root, place))
        if source == FORWARDER:  # bwrap copies the text in: no path of the harness shows in the box
            held.append(_handed_over(files, source.read_bytes()))
            named += ["--ro-bind-data", str(held[-1]), at]
        else:
            named += ["--ro-bind", str(source), at]
    argv = [
        *("--unshare-all", "--unshare-user", "--disable-userns"),
        *("--die-with-parent", "--new-session", "--hostname", "pilot"),
        *("--seccomp", str(program)),
        *SYSTEM,
        *("--bind", str(tmp), str(BOX_TMP)),  # before the root, which may lie under /tmp
        *pins,
        *("--bind", str(root), str(root)),
        *("--ro-bind", str(passwd), "/etc/passwd"),
        *("--ro-bind", str(group), "/etc/group"),
        *named,
        *("--remount-ro", "/"),  # after every mount, which needs its mount point made
    ]
    return Boxed(argv, tuple(held))


@contextlib.contextmanager
def box_argv(
    root: Path,
    cwd: Path,
    command: Sequence[str],
    *,
    read_only: Mapping[Path, Path] | None = None,
) -> Iterator[Boxed]:
    """How to run `command` in `cwd` in a box, with each `read_only` source at its place.

    A place lies right under the root. It also makes what the box mounts from the root: `tmp`, and
    `etc` with the user files. Enter it on the main thread, only when no box of this root is still
    alive, and start the argv once inside the block: the descriptors are closed on the way out.
    """
    if threading.current_thread() is not threading.main_thread():
        raise BoxError("only the main thread may start a box: the box dies with that thread")
    if platform.machine() != MACHINE:
        raise BoxError(f"the box's filter is written for {MACHINE}, and nothing runs without it")
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise BoxError("bwrap is not on PATH, and nothing runs without the box")
    with contextlib.ExitStack() as files:
        try:
            box = _boxed(files, root, read_only or {})
        except OSError as error:  # what an earlier box left in the way
            raise BoxError(f"the box cannot be made from {root}: {error}") from error
        yield Boxed([bwrap, *box.argv, "--chdir", str(cwd), "--", *command], box.pass_fds)


def _read_back(file: IO[bytes]) -> bytes:
    file.seek(0)
    return file.read()


class BoxRun(TypedDict):
    """The keyword arguments of `run_boxed`."""

    env: Mapping[str, str]  # the whole environment of the command
    timeout: float
    read_only: NotRequired[Mapping[Path, Path] | None]  # as in `box_argv`
    stdin: NotRequired[bytes]  # no more than a pipe takes at once


def run_boxed(
    root: Path, cwd: Path, command: Sequence[str], **run: Unpack[BoxRun]
) -> subprocess.CompletedProcess[bytes]:
    """Run `command` in a box to its end, or to `timeout`; nothing of it is left either way.

    stdin is /dev/null, or a pipe with `stdin`, which what reads it gets once. A timeout raises
    `subprocess.TimeoutExpired` with the output so far.
    """
    env, timeout, given = run["env"], run["timeout"], run.get("stdin")
    if given is not None and len(given) > select.PIPE_BUF:  # the write could outlast `timeout`
        raise BoxError(f"stdin has {len(given)} bytes, more than a pipe takes at once")
    with (
        box_argv(root, cwd, command, read_only=run.get("read_only")) as box,
        tempfile.TemporaryFile() as out,
        tempfile.TemporaryFile() as err,
    ):
        argv = box.argv
        process = start_group(
            argv,
            stdin=subprocess.DEVNULL if given is None else subprocess.PIPE,
            stdout=out,
            stderr=err,
            env=dict(env),
            pass_fds=box.pass_fds,
        )
        try:
            try:
                process.communicate(given, timeout=timeout)  # writes `given`, then waits
            finally:
                code = stop_group(process, STOP_GRACE)
        except subprocess.TimeoutExpired:
            raise subprocess.TimeoutExpired(
                argv, timeout, output=_read_back(out), stderr=_read_back(err)
            ) from None
        return subprocess.CompletedProcess(argv, code, _read_back(out), _read_back(err))


# The forwarder, inside the box


def forwarder_bind(socket_path: Path) -> dict[Path, Path]:
    """The `read_only` entry a box needs to run `forwarded(socket_path, ...)`.

    `box_argv` gives the box a copy of the script, and the socket has to lie right under the root.
    """
    return {FORWARDER: socket_path.with_name(FORWARDER.name)}


def forwarded(socket_path: Path, command: Sequence[str], *, fds: Sequence[int] = ()) -> list[str]:
    """`command` behind the forwarder to `socket_path`, keeping the descriptors `fds`.

    The box needs `forwarder_bind(socket_path)`, and the socket right under its root.
    """
    return [
        *(PYTHON, "-I", str(socket_path.with_name(FORWARDER.name)), str(socket_path)),
        *(f"--fd={fd}" for fd in fds),
        "--",
        *command,
    ]


# The door


class _Door(socketserver.ThreadingUnixStreamServer):
    """A `CONNECT` proxy on a unix socket, for one target."""

    def __init__(self, path: Path, allowed: str) -> None:
        super().__init__(str(path), _Visitor)
        self.allowed = allowed
        self.refused: list[str] = []
        self._open: list[socket.socket] = []
        self._lock = threading.Lock()
        self._closing = False

    def hold(self, connection: socket.socket) -> None:
        """Remember `connection`, so that closing the door ends it."""
        with self._lock:
            if self._closing:
                _hang_up(connection)
            else:
                self._open.append(connection)

    def hang_up_all(self) -> None:
        with self._lock:
            self._closing = True
            for connection in self._open:
                _hang_up(connection)


def _hang_up(connection: socket.socket) -> None:
    with contextlib.suppress(OSError):  # already closed
        connection.shutdown(socket.SHUT_RDWR)


def _request_head(client: socket.socket) -> tuple[bytes, bytes] | None:
    """The head of a request and what came after it, or None when no head arrives."""
    client.settimeout(HEAD_SECONDS)
    received = b""
    while b"\r\n\r\n" not in received:
        if len(received) > HEAD_BYTES or not (chunk := client.recv(HEAD_BYTES)):
            return None
        received += chunk
    client.settimeout(None)
    head, _, rest = received.partition(b"\r\n\r\n")
    return head, rest


def _answer(client: socket.socket, status: str) -> None:
    client.sendall(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\n\r\n".encode())


def _tunnel(door: _Door, client: socket.socket, early: bytes) -> None:
    host, _, port = door.allowed.rpartition(":")
    try:
        upstream = socket.create_connection((host, int(port)), timeout=HEAD_SECONDS)
    except OSError:
        _answer(client, "502 Bad Gateway")
        return
    with upstream:
        upstream.settimeout(None)
        door.hold(upstream)
        client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
        upstream.sendall(early)
        forward.relay(client, upstream)


class _Visitor(socketserver.BaseRequestHandler):
    server: _Door
    request: socket.socket

    def setup(self) -> None:
        self.server.hold(self.request)

    def handle(self) -> None:
        with contextlib.suppress(OSError):  # a visitor that leaves mid-way is no news
            received = _request_head(self.request)
            if received is None:
                return
            head, early = received
            words = head.split(b"\r\n")[0].decode("ascii", errors="replace").split()
            if words[:2] == ["CONNECT", self.server.allowed]:
                _tunnel(self.server, self.request, early)
                return
            target = words[1] if len(words) > 1 else " ".join(words)
            self.server.refused.append(target[:TARGET_LIMIT])
            _answer(self.request, "403 Forbidden")


@contextlib.contextmanager
def door(socket_path: Path, allowed: str = API) -> Iterator[list[str]]:
    """A proxy on `socket_path` that reaches `allowed` and nothing else.

    It yields the list of the refused targets, filled while the door is open. On the way out every
    connection is closed, the threads are joined and the socket is removed.
    """
    try:
        socket_path.unlink(missing_ok=True)
        opened = _Door(socket_path, allowed)
    except OSError as error:
        raise BoxError(f"the door cannot be opened at {socket_path}: {error}") from error
    with opened as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server.refused
        finally:
            server.shutdown()
            thread.join()
            server.hang_up_all()  # first: server_close waits for every visitor's thread
            # A box can leave a folder here; the next door refuses it, and this run's end stands.
            with contextlib.suppress(OSError):
                socket_path.unlink(missing_ok=True)
