"""The box an agent session runs in, and the one door through which it reaches the model API.

The box is bubblewrap: every namespace fresh, so no IP network but loopback, and a file system made
of the system's programs, the caller's root and the sources the caller names. There is no way to run
without it. A network namespace does not cover `AF_VSOCK`, which a virtual machine (WSL2 too) has to
its host: nothing here closes that.

The root is the one place a boxed command can write, and it stays from one box to the next. So
nothing a box left there is followed on the way to the next one: a symbolic link where a mount goes
is refused, and the user files are written anew.

`--die-with-parent` follows the thread that started the box, not the process, so only the main
thread may start one. A caller that starts the argv itself starts it on the thread that built it.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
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


class BoxError(Exception):
    """No box can be made: the message says why."""


# The box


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
    """`place` as a mount point, which has to lie under the root."""
    if ".." in place.parts or root not in place.parents:
        raise BoxError(f"{place} is not a place under the root {root}")
    _refuse_links(root, place)
    return place


def box_argv(
    root: Path,
    cwd: Path,
    command: Sequence[str],
    *,
    read_only: Mapping[Path, Path] | None = None,
) -> list[str]:
    """The `bwrap` argv that runs `command` in `cwd`, with each `read_only` source at its place.

    It also makes what the box mounts from the root: `tmp`, and `etc` with the user files. Call it
    on the main thread, and only when no box of this root is still alive.
    """
    if threading.current_thread() is not threading.main_thread():
        raise BoxError("only the main thread may start a box: the box dies with that thread")
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise BoxError("bwrap is not on PATH, and nothing runs without the box")
    tmp = _own_dir(root, root / "tmp")
    passwd, group = _write_users(root)
    if root.is_relative_to(BOX_TMP):
        # The root's mount point is then inside the box's /tmp, which is the root's own tmp.
        _refuse_links(tmp, tmp / root.relative_to(BOX_TMP))
    named = [
        word
        for source, place in (read_only or {}).items()
        for word in ("--ro-bind", str(source), str(_place(root, place)))
    ]
    return [
        bwrap,
        *("--unshare-all", "--die-with-parent", "--new-session", "--hostname", "pilot"),
        *SYSTEM,
        *("--bind", str(tmp), str(BOX_TMP)),  # before the root, which may lie under /tmp
        *("--bind", str(root), str(root)),
        *("--ro-bind", str(passwd), "/etc/passwd"),
        *("--ro-bind", str(group), "/etc/group"),
        *named,
        *("--chdir", str(cwd)),
        "--",
        *command,
    ]


def _read_back(file: IO[bytes]) -> bytes:
    file.seek(0)
    return file.read()


class BoxRun(TypedDict):
    """The keyword arguments of `run_boxed`."""

    env: Mapping[str, str]  # the whole environment of the command
    timeout: float
    read_only: NotRequired[Mapping[Path, Path] | None]  # as in `box_argv`


def run_boxed(
    root: Path, cwd: Path, command: Sequence[str], **run: Unpack[BoxRun]
) -> subprocess.CompletedProcess[bytes]:
    """Run `command` in a box to its end, or to `timeout`; nothing of it is left either way.

    stdin is /dev/null. A timeout raises `subprocess.TimeoutExpired` with the output so far.
    """
    argv = box_argv(root, cwd, command, read_only=run.get("read_only"))
    env, timeout = run["env"], run["timeout"]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = start_group(argv, stdout=out, stderr=err, env=dict(env))
        try:
            try:
                process.wait(timeout=timeout)
            finally:
                code = stop_group(process, STOP_GRACE)
        except subprocess.TimeoutExpired:
            raise subprocess.TimeoutExpired(
                argv, timeout, output=_read_back(out), stderr=_read_back(err)
            ) from None
        return subprocess.CompletedProcess(argv, code, _read_back(out), _read_back(err))


# The forwarder, inside the box


def forwarder_bind(socket_path: Path) -> dict[Path, Path]:
    """The `read_only` entry a box needs to run `forwarded(socket_path, ...)`."""
    return {FORWARDER: socket_path.with_name(FORWARDER.name)}


def forwarded(socket_path: Path, command: Sequence[str], *, fds: Sequence[int] = ()) -> list[str]:
    """`command` behind the forwarder to `socket_path`, keeping the descriptors `fds`.

    The box needs `forwarder_bind(socket_path)`, and the socket under its root.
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
    socket_path.unlink(missing_ok=True)
    with _Door(socket_path, allowed) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield server.refused
        finally:
            server.shutdown()
            thread.join()
            server.hang_up_all()  # first: server_close waits for every visitor's thread
            socket_path.unlink(missing_ok=True)
