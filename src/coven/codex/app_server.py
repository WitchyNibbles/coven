"""Ask `codex app-server` a few questions, one JSON object per line on its stdin and stdout.

It runs on a user's machine, so every wait ends at one deadline for the whole block, the server's
group is stopped on the way out, and of what it printed only an error's number reaches a message:
its answers can hold unrelated config.

The stop comes on top of that deadline: up to 1 s more for a server that ignores TERM, and 5 s
after that for one that even KILL does not end.
"""

import contextlib
import json
import os
import selectors
import subprocess
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Final

from coven import paths, safe_json
from coven.errors import CovenError
from coven.proc import signals_end_group, start_group, stop_group

# What the server gets to end on TERM before the KILL.
STOP_GRACE: Final = 1.0
# What a server that closed a pipe gets to exit, so that its status can be reported.
_EXIT_WAIT: Final = 1.0
_CHUNK: Final = 65536


class AppServerError(CovenError):
    """The app-server did not give a usable answer."""


class AppServer:
    """A conversation with a running app-server; `app_server` makes one."""

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        stdin: IO[bytes],
        stdout: IO[bytes],
        timeout: float,
    ) -> None:
        # The pipes, not their numbers: once closed, a number can name another file.
        # A write to a server that stopped reading must not outlast the deadline either.
        os.set_blocking(stdin.fileno(), False)
        self._process = process
        self._stdin = stdin
        self._stdout = stdout
        self._timeout = timeout
        self._deadline = time.monotonic() + timeout
        self._unread = bytearray()
        self._last_id = 0

    def call(self, method: str, params: Mapping[str, object] | None = None) -> dict[str, object]:
        """The `result` of one request."""
        self._last_id += 1
        request: dict[str, object] = {"id": self._last_id, "method": method}
        if params is not None:
            request["params"] = dict(params)
        self._send(request, method)
        answer = self._answer(method)
        if "error" in answer:
            name = _error_name(answer["error"])
            raise AppServerError(f"codex app-server answered {method} with {name}")
        result = answer.get("result")
        if not isinstance(result, dict):
            raise AppServerError(f"codex app-server gave no result object for {method}")
        return result

    def _initialize(self, client: Mapping[str, str]) -> None:
        self.call("initialize", {"clientInfo": client, "capabilities": {"experimentalApi": True}})
        self._send({"method": "initialized"}, "initialized")

    def _send(self, message: Mapping[str, object], method: str) -> None:
        unsent = memoryview(f"{json.dumps(message)}\n".encode())
        while unsent:
            self._wait(self._stdin, selectors.EVENT_WRITE, method)
            try:
                unsent = unsent[os.write(self._stdin.fileno(), unsent) :]
            except BrokenPipeError as error:
                raise AppServerError(
                    f"codex app-server stopped reading at {method}{self._exit_note()}"
                ) from error

    def _answer(self, method: str) -> dict[str, object]:
        """The next line that answers the last request; every other line is skipped."""
        while True:
            try:
                message = safe_json.loads(self._line(method).decode(errors="replace"))
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            number = message.get("id")
            # `type`, because 1.0 and true equal 1. A request of the server's own may carry the
            # same number; only an answer has `result` or `error`.
            if type(number) is int and number == self._last_id:
                if "result" in message or "error" in message:
                    return message

    def _line(self, method: str) -> bytes:
        while (end := self._unread.find(b"\n")) < 0:
            self._wait(self._stdout, selectors.EVENT_READ, method)
            chunk = os.read(self._stdout.fileno(), _CHUNK)
            if not chunk:
                raise AppServerError(
                    f"codex app-server ended before it answered {method}{self._exit_note()}"
                )
            self._unread += chunk
        line = bytes(self._unread[:end])
        del self._unread[: end + 1]
        return line

    def _wait(self, pipe: IO[bytes], event: int, method: str) -> None:
        """Return when `pipe` is ready for `event`; raise once the deadline has passed."""
        remaining = self._deadline - time.monotonic()
        with selectors.DefaultSelector() as selector:
            selector.register(pipe, event)
            if remaining <= 0 or not selector.select(remaining):
                raise AppServerError(
                    f"codex app-server did not answer {method}; the {self._timeout:g} s for the"
                    f" whole app-server session ran out{self._exit_note()}"
                )

    def _exit_note(self) -> str:
        """The server's exit status, for the end of an error message; empty while it runs."""
        left = max(0.0, self._deadline - time.monotonic())
        try:
            status = self._process.wait(timeout=min(left, _EXIT_WAIT))
        except subprocess.TimeoutExpired:
            return ""
        return f" (exit status {status})"


def _error_name(error: object) -> str:
    """The error's number when it has one; never its message or data."""
    code = error.get("code") if isinstance(error, dict) else None
    return f"error {code}" if type(code) is int else "an error"


def _coven_version() -> str:
    manifest = paths.root() / ".claude-plugin/plugin.json"
    try:
        content = safe_json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AppServerError(f"cannot read coven's version from {manifest}: {error}") from error
    version = content.get("version") if isinstance(content, dict) else None
    if not isinstance(version, str):
        raise AppServerError(f"cannot read coven's version from {manifest}")
    return version


@contextmanager
def app_server(
    argv: Sequence[str], *, cwd: Path, env: Mapping[str, str], timeout: float = 30
) -> Iterator[AppServer]:
    """Start `argv`, shake hands, and stop its whole group when the block ends.

    `timeout` seconds cover the whole block, the handshake and every call in it.
    """
    client = {"name": "coven", "title": "Coven", "version": _coven_version()}
    with signals_end_group() as guard:
        try:
            process = start_group(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
                cwd=cwd,
                env=dict(env),
            )
        except OSError as error:
            raise AppServerError(f"could not start the codex app-server: {error}") from error
        # Both are there: PIPE was asked for above.
        pipes = [pipe for pipe in (process.stdin, process.stdout) if pipe is not None]
        try:
            guard.arm(process.pid)
            stdin, stdout = pipes
            server = AppServer(process, stdin, stdout, timeout)
            server._initialize(client)
            yield server
        finally:
            # A server that even KILL cannot end must not hide the error that brought us here.
            with contextlib.suppress(subprocess.TimeoutExpired):
                stop_group(process, STOP_GRACE)
            # Not `with process`: that ends with a wait that has no limit.
            for pipe in pipes:
                pipe.close()
