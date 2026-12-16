"""coven's one long-lived `opencode serve` per profile: start, stop and status."""

from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import urlencode, urlsplit

from coven import proc
from coven.opencode import runtime
from coven.opencode.canary import (
    AUTH_VAR,
    GRACE,
    USERNAME_ENV,
    data_items,
    http_json,
    listening_url,
)
from coven.opencode.profile import Layout, OpencodeError, Profile
from coven.settings import write_atomic

type Spawn = Callable[..., subprocess.Popen[bytes]]
type Kill = Callable[[int, int], None]

HOST: Final = "127.0.0.1"
PASSWORD_MODE: Final = 0o600
# The port is no secret; the server guard reads it, and a half-written file would refuse loopback.
PORT_MODE: Final = 0o644
POLL: Final = 0.05
# After SIGKILL the process is gone within a moment; this only bounds a stuck wait.
KILL_WAIT: Final = 5.0
PM_ROLE: Final = "pm"
MORE_SESSIONS: Final = "more sessions exist; this list may be incomplete"
STARTING: Final = "a server is starting"
UNKNOWN_ASK: Final = "unknown id"
ACTIVE_PATH: Final = "/api/session/active"
SESSIONS_PATH: Final = "/api/session"
# A listing longer than this many pages is cut and said so; 2.3.2 pages hold 50 sessions.
MAX_SESSION_PAGES: Final = 20


class ServeError(OpencodeError):
    """The server could not start or stop; the message names what to look at."""


@dataclass(frozen=True)
class ServeFiles:
    password: Path
    port: Path
    pid: Path
    log: Path
    lock: Path


@dataclass(frozen=True)
class ServerInfo:
    pid: int
    port: int


def files(layout: Layout) -> ServeFiles:
    folder = layout.serve_dir
    return ServeFiles(
        folder / "password", folder / "port", folder / "pid", folder / "log", folder / "start.lock"
    )


def server_exe(layout: Layout) -> Path:
    """The runtime's `opencode.exe`, resolved: the CLI execs into it, so no wrapper holds the port."""
    return Path(os.path.realpath(runtime.binary_path(layout)))


def _read_int(path: Path) -> int | None:
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return None


def _is_server(pid: int, layout: Layout) -> bool:
    """Whether `pid` is a live process running the runtime's binary (a gone or reused pid is not;
    nor is a zombie, a dead child nobody reaped yet, whose `/proc/<pid>/exe` cannot be read)."""
    expected = str(server_exe(layout))
    try:
        return os.path.realpath(f"/proc/{pid}/exe") == expected
    except OSError:
        return False


def running(layout: Layout) -> ServerInfo | None:
    paths = files(layout)
    pid = _read_int(paths.pid)
    port = _read_int(paths.port)
    if pid is None or port is None or not _is_server(pid, layout):
        return None
    return ServerInfo(pid, port)


def read_password(layout: Layout) -> str:
    """The saved server password (Raise OpencodeError when it cannot be read)."""
    try:
        return files(layout).password.read_text().strip()
    except OSError as error:
        raise OpencodeError(f"cannot read the server password: {error}") from error


def _password(paths: ServeFiles) -> str:
    """The saved password, or a new one: 32 random bytes as hex, readable by the owner only."""
    paths.password.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        saved = paths.password.read_text().strip()
    except FileNotFoundError:
        saved = ""
    if saved:
        return saved
    fresh = secrets.token_hex(32)
    write_atomic(paths.password, f"{fresh}\n".encode(), mode=PASSWORD_MODE, backup=False)
    return fresh


def _require_free(port: int) -> None:
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((HOST, port))
        except OSError as error:
            raise ServeError(f"port {port} in use") from error


def _server_env(profile: Profile, layout: Layout, password: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k != USERNAME_ENV}
    return runtime.run_env(profile, layout, base, offline=False) | {AUTH_VAR: password}


def _spawn(
    spawn: Spawn, binary: Path, port: int, env: dict[str, str], layout: Layout
) -> subprocess.Popen[bytes]:
    argv = [str(binary), "serve", "--hostname", HOST, "--port", str(port)]
    log = files(layout).log
    try:
        # emptied first so `_listening_port` reads only this run; opened for append so the
        # plugin's own writes to the log (undelivered notices) are not overwritten by the server's
        log.write_bytes(b"")
        with log.open("ab") as output:
            return spawn(
                argv,
                env=env,
                cwd=layout.home,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
    except OSError as error:
        raise ServeError(f"cannot start {binary}: {error}") from error


def _wait_for[T](
    attempt: Callable[[], T | None],
    process: subprocess.Popen[bytes],
    what: str,
    wait_s: float,
    log: Path,
) -> T:
    """Poll `attempt` until it gives a value; fail when the server exits or `wait_s` runs out.
    `what` is a verb in the past tense (`listened`)."""
    deadline = time.monotonic() + wait_s
    while True:
        found = attempt()
        if found is not None:
            return found
        if process.poll() is not None:
            raise ServeError(f"the server exited before it {what}; see {log}")
        if time.monotonic() >= deadline:
            raise ServeError(f"the server had not {what} within {wait_s:g} s; see {log}")
        time.sleep(POLL)


def _listening_port(log: Path) -> int | None:
    for line in log.read_text(errors="replace").splitlines():
        if url := listening_url(line):
            return urlsplit(url).port
    return None


def _answers(port: int, password: str) -> bool | None:
    try:
        http_json("GET", f"http://{HOST}:{port}/api/session", password)
    except OpencodeError:
        return None
    return True


def start(
    layout: Layout,
    profile: Profile,
    port: int | None = None,
    *,
    spawn: Spawn = subprocess.Popen,
    wait_s: float = 20.0,
) -> ServerInfo:
    """Start the server detached and return once it answers with the saved password."""
    paths = files(layout)
    with _start_lock(paths.lock, wait_s):
        if (info := running(layout)) is not None:
            raise ServeError(f"a server is already running on port {info.port}")
        if port is not None:
            _require_free(port)
        binary = runtime.checked_binary(layout, os.environ)
        password = _password(paths)
        env = _server_env(profile, layout, password)
        # The server leads its own session, so a TERM or HUP to coven does not reach it. The guard
        # covers the start; a server that is up is meant to outlive this call, and `stop` ends it.
        with proc.signals_end_group() as guard:
            process = _spawn(spawn, binary, port or 0, env, layout)
            guard.arm(process.pid)
            log = paths.log
            try:
                bound = _wait_for(lambda: _listening_port(log), process, "listened", wait_s, log)
                _wait_for(lambda: _answers(bound, password), process, "answered", wait_s, log)
                paths.pid.write_text(f"{process.pid}\n")
                write_atomic(paths.port, f"{bound}\n".encode(), mode=PORT_MODE, backup=False)
            except BaseException:
                proc.stop_group(process, GRACE)
                raise
    return ServerInfo(process.pid, bound)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _create_lock(lock: Path) -> int:
    return os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)


def _starting(lock: Path) -> ServeError:
    return ServeError(f"{STARTING}: {lock} is held; remove it if no start is running")


def _lock_is_stale(lock: Path, wait_s: float) -> bool:
    """A lock whose holder's pid is gone, or one with no pid that is older than a start may take
    (a crash between its creation and the pid write); a live holder never goes stale by age."""
    holder = _read_int(lock)
    if holder is not None:
        return not _alive(holder)
    try:
        return time.time() - lock.stat().st_mtime > wait_s
    except OSError:
        return True


@contextmanager
def _start_lock(lock: Path, wait_s: float) -> Iterator[None]:
    """Hold the start lock, a file made with O_EXCL that names its holder's pid, around the check
    that no server runs and the spawn. A live holder refuses with STARTING, and so does a lock
    still being written (no pid yet, younger than `wait_s`); a stale lock is replaced."""
    lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        handle = _create_lock(lock)
    except FileExistsError:
        if not _lock_is_stale(lock, wait_s):
            raise _starting(lock) from None
        # shortcut: two starts that find the same stale lock at once can both replace it; add an
        # fcntl lock if concurrent starts right after a crashed one ever matter.
        lock.unlink(missing_ok=True)
        try:
            handle = _create_lock(lock)
        except FileExistsError:
            raise _starting(lock) from None
    try:
        with os.fdopen(handle, "w") as stream:
            stream.write(f"{os.getpid()}\n")
        yield
    finally:
        lock.unlink(missing_ok=True)


def _gone(pid: int, layout: Layout, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while _is_server(pid, layout):
        if time.monotonic() >= deadline:
            return False
        time.sleep(POLL)
    return True


def _terminate(pid: int, layout: Layout, grace_s: float, kill: Kill) -> None:
    """SIGTERM the server's group, then SIGKILL it once `grace_s` has passed (Raise ServeError if
    it still runs). The server's pid is its group's id: `_spawn` starts it in its own session.

    The SIGKILL also follows a leader that obeyed SIGTERM: a member that ignores it must not stay.
    """
    try:
        kill(pid, signal.SIGTERM)
        gone = _gone(pid, layout, grace_s)
        kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    if not gone and not _gone(pid, layout, KILL_WAIT):
        raise ServeError(f"process {pid} did not stop")


def stop(layout: Layout, *, grace_s: float = 10.0, kill: Kill = os.killpg) -> bool:
    """Stop the running server; True when there was one. Once it is gone, removes the pid and
    port and keeps the password; a server that does not stop keeps them (Raise ServeError)."""
    paths = files(layout)
    info = running(layout)
    if info is not None:
        _terminate(info.pid, layout, grace_s, kill)
    paths.pid.unlink(missing_ok=True)
    paths.port.unlink(missing_ok=True)
    return info is not None


def _sub(value: object, key: str) -> object:
    return value.get(key) if isinstance(value, dict) else None


def _pm_code(session: dict[str, object]) -> str | None:
    """The code of a PM root session, None for any other session."""
    if session.get("parentID"):
        return None
    coven = _sub(session.get("metadata"), "coven")
    code = _sub(coven, "code")
    return code if _sub(coven, "role") == PM_ROLE and isinstance(code, str) else None


def _ask_id(ask: dict[str, object]) -> str:
    """A waiting ask's `id`, else its `requestID`, else UNKNOWN_ASK."""
    found = (ask.get(key) for key in ("id", "requestID"))
    return next((each for each in found if isinstance(each, str) and each), UNKNOWN_ASK)


def _pm_line(code: str, session: dict[str, object], busy: bool, asks: list[str]) -> str:
    parts = [f"pm-{code}", "busy" if busy else "idle"]
    title = session.get("title")
    if isinstance(title, str) and title != f"pm-{code}":
        parts.append(f'"{title}"')
    if isinstance(outcome := session.get("outcome"), str):
        parts.append(f"last {outcome}")
    parts.extend(f"ASK WAITING (bug) {ask}" for ask in asks)
    return "  ".join(parts)


def _active_ids(payload: object, path: str) -> set[str]:
    """The ids of the sessions whose turn runs: 2.3.2 answers `{"data": {<id>: {"type": ...}}}`,
    an empty object while all rest (Raise OpencodeError for any other shape)."""
    data = _sub(payload, "data")
    if not isinstance(data, dict):
        raise OpencodeError(f"GET {path} returned no data object")
    return set(data)


def _next_page(listing: object) -> str | None:
    """The path of the page after `listing`: 2.3.2 puts a string in `cursor.next` on every page
    that has sessions and null on the page after the last (None when there is no next page)."""
    after = _sub(_sub(listing, "cursor"), "next")
    if isinstance(after, str) and after:
        return f"{SESSIONS_PATH}?{urlencode({'cursor': after})}"
    return None


def _sessions(fetch: Callable[[str], object]) -> tuple[list[dict[str, object]], bool]:
    """Every session of the listing, and whether the page cap stopped the walk."""
    sessions: list[dict[str, object]] = []
    path = SESSIONS_PATH
    for _ in range(MAX_SESSION_PAGES):
        listing = fetch(path)
        sessions.extend(data_items(listing, path))
        if (after := _next_page(listing)) is None:
            return sessions, False
        path = after
    return sessions, True


def _pm_lines(info: ServerInfo, password: str) -> list[str]:
    def fetch(path: str) -> object:
        return http_json("GET", f"http://{HOST}:{info.port}{path}", password)

    def get(path: str) -> list[dict[str, object]]:
        return data_items(fetch(path), path)

    busy = _active_ids(fetch(ACTIVE_PATH), ACTIVE_PATH)
    sessions, cut = _sessions(fetch)
    lines = []
    for session in sessions:
        code, session_id = _pm_code(session), session.get("id")
        if code is None or not isinstance(session_id, str):
            continue
        asks = [_ask_id(ask) for ask in get(f"/api/session/{session_id}/permission")]
        lines.append(_pm_line(code, session, session_id in busy, asks))
    if cut:
        lines.append(MORE_SESSIONS)
    return lines


def status(layout: Layout) -> list[str]:
    """`stopped`, or `running pid P port N` and a line per PM session. Read-only."""
    info = running(layout)
    if info is None:
        return ["stopped"]
    head = f"running pid {info.pid} port {info.port}"
    try:
        return [head, *_pm_lines(info, read_password(layout))]
    except OpencodeError as error:
        return [head, f"sessions unavailable: {error}"]
