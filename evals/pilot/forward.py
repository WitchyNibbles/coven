"""Runs inside the box: a loopback port there, piped to the door's socket, around one command.

    /usr/bin/python3 -I forward.py SOCKET [--fd=N ...] -- COMMAND ...

The box has no IP network but loopback, so a session reaches the API through this port only. `{port}`
in a value of the environment becomes the port's number. The command gets the named descriptors,
signals are passed on to it, and its exit code is this script's.

It is bound into the box by itself: the standard library is all it may import.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import signal
import socket
import subprocess
import sys
import threading
from collections.abc import Iterator, Mapping, Sequence
from types import FrameType
from typing import Final

PORT_MARK: Final = "{port}"
PASSED_ON: Final = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
CHUNK: Final = 65536


def relay(one: socket.socket, other: socket.socket) -> None:
    """Copy bytes both ways until both sides have said all; an error on either ends both."""
    back = threading.Thread(target=_copy, args=(other, one), daemon=True)
    back.start()
    _copy(one, other)
    back.join()


def _copy(source: socket.socket, target: socket.socket) -> None:
    try:
        while chunk := source.recv(CHUNK):
            target.sendall(chunk)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        for end in (source, target):
            with contextlib.suppress(OSError):
                end.shutdown(socket.SHUT_RDWR)


def _join(client: socket.socket, socket_path: str) -> None:
    with client, socket.socket(socket.AF_UNIX) as door:
        with contextlib.suppress(OSError):  # no door: the client sees its connection close
            door.connect(socket_path)
            relay(client, door)


def _serve(server: socket.socket, socket_path: str) -> None:
    with contextlib.suppress(OSError):  # the server is closed when the command has ended
        while True:
            client, _ = server.accept()
            threading.Thread(target=_join, args=(client, socket_path), daemon=True).start()


@contextlib.contextmanager
def _listening(socket_path: str) -> Iterator[int]:
    with socket.create_server(("127.0.0.1", 0)) as server:
        thread = threading.Thread(target=_serve, args=(server, socket_path), daemon=True)
        thread.start()
        try:
            yield server.getsockname()[1]
        finally:
            server.shutdown(socket.SHUT_RDWR)  # wakes the accept, which close alone does not
            thread.join()


def _run(command: Sequence[str], env: Mapping[str, str], fds: Sequence[int]) -> int:
    """The command's exit code; a signal that came before it started reaches it all the same."""
    early: list[int] = []
    started: list[subprocess.Popen[bytes]] = []

    def pass_on(signum: int, _frame: FrameType | None) -> None:
        if started:
            started[0].send_signal(signum)
        else:
            early.append(signum)

    previous = {signum: signal.signal(signum, pass_on) for signum in PASSED_ON}
    try:
        started.append(subprocess.Popen(command, env=env, pass_fds=fds))
        for fd in fds:
            os.close(fd)  # the command has its own: none is left here to be read or held open
        for signum in early:
            started[0].send_signal(signum)
        code = started[0].wait()
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
    return code if code >= 0 else 128 - code


def main(argv: Sequence[str]) -> int:
    split = list(argv).index("--")
    parser = argparse.ArgumentParser(prog="forward.py")
    parser.add_argument("socket")
    parser.add_argument("--fd", type=int, action="append", default=[])
    args = parser.parse_args(argv[:split])
    with _listening(args.socket) as port:
        env = {name: value.replace(PORT_MARK, str(port)) for name, value in os.environ.items()}
        return _run(argv[split + 1 :], env, args.fd)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
