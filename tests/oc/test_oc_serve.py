"""`coven opencode serve`: start, stop and status against a fake `opencode` that binds 127.0.0.1."""

import os
import re
import signal
import socket
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
from doctor_kit import Good
from reaping import alive, wait_until_dead
from serve_kit import LAST_CURSOR, Procs, install_fake, start

from coven import cli
from coven.opencode import serve
from coven.opencode.canary import http_json
from coven.opencode.profile import OpencodeError

PASSWORD_SHAPE = re.compile(r"[0-9a-f]{64}")

pytestmark = pytest.mark.usefixtures("interpreter_is_the_server")


@pytest.fixture
def fake(good: Good, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Good:
    install_fake(tmp_path, monkeypatch)
    return good


def test_start_writes_password_port_pid_and_answers(fake: Good, procs: Procs) -> None:
    info = start(fake, procs)

    files = serve.files(fake.layout)
    password = files.password.read_text().strip()
    assert PASSWORD_SHAPE.fullmatch(password)
    assert stat.S_IMODE(files.password.stat().st_mode) == 0o600
    assert int(files.pid.read_text()) == procs.started[0].pid == info.pid
    assert int(files.port.read_text()) == info.port
    assert f"server listening on http://127.0.0.1:{info.port}" in files.log.read_text()
    assert serve.running(fake.layout) == info


def test_a_port_file_write_that_fails_leaves_the_old_port_file_whole(
    fake: Good, procs: Procs, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server guard reads a port file that is there but not a port as "refuse every loopback
    # port", so a reader must never see it half written: a write that dies midway leaves the
    # earlier file as it was, and no stray file in the serve folder.
    files = serve.files(fake.layout)
    files.password.parent.mkdir(parents=True, exist_ok=True)
    files.password.write_text("0" * 64 + "\n")  # kept by the start, so only the port file syncs
    files.port.write_text("11111\n")

    def failing_sync(_fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", failing_sync)

    with pytest.raises(OSError, match="disk full"):
        start(fake, procs)

    assert files.port.read_text() == "11111\n"
    assert list(files.port.parent.glob("coven-*")) == []


def test_a_started_server_leaves_a_whole_port_file_and_no_stray_file(
    fake: Good, procs: Procs
) -> None:
    info = start(fake, procs)

    files = serve.files(fake.layout)
    assert files.port.read_text() == f"{info.port}\n"
    assert stat.S_IMODE(files.port.stat().st_mode) == serve.PORT_MODE
    assert list(files.port.parent.glob("coven-*")) == []


def test_password_is_kept_across_starts(fake: Good, procs: Procs) -> None:
    start(fake, procs)
    first = serve.files(fake.layout).password.read_text()
    assert serve.stop(fake.layout, grace_s=5.0)

    start(fake, procs)

    assert serve.files(fake.layout).password.read_text() == first


def test_second_start_is_refused(fake: Good, procs: Procs) -> None:
    info = start(fake, procs)

    with pytest.raises(serve.ServeError, match=f"a server is already running on port {info.port}"):
        start(fake, procs)
    assert len(procs.started) == 1


def test_stale_pid_of_other_process_is_replaced(fake: Good, procs: Procs) -> None:
    other = subprocess.Popen(["sleep", "60"])
    procs.started.append(other)
    files = serve.files(fake.layout)
    files.pid.parent.mkdir(parents=True)
    files.pid.write_text(f"{other.pid}\n")
    files.port.write_text("1\n")
    assert serve.running(fake.layout) is None

    info = start(fake, procs)

    assert info.pid == procs.started[1].pid != other.pid
    assert int(files.pid.read_text()) == info.pid
    assert other.poll() is None


def test_stop_kills_and_removes_pid_and_port_keeps_password(fake: Good, procs: Procs) -> None:
    info = start(fake, procs)
    files = serve.files(fake.layout)

    assert serve.stop(fake.layout, grace_s=5.0) is True

    assert procs.started[0].wait(timeout=5) != 0
    assert not files.pid.exists()
    assert not files.port.exists()
    assert files.password.is_file()
    assert serve.running(fake.layout) is None
    assert info.pid == procs.started[0].pid
    assert serve.stop(fake.layout) is False


def test_stop_of_a_server_that_died_unreaped_succeeds(
    fake: Good, procs: Procs, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A dead child nobody has reaped is a zombie: resolving its /proc/<pid>/exe raises.
    start(fake, procs)
    files = serve.files(fake.layout)
    resolve = os.path.realpath

    def zombie_proc(path: str, *args: Any, **kwargs: Any) -> str:
        if str(path).startswith("/proc/"):
            raise FileNotFoundError(2, "No such file or directory", str(path))
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(serve.os.path, "realpath", zombie_proc)

    assert serve.running(fake.layout) is None
    assert serve.stop(fake.layout, grace_s=0.2) is False
    assert not files.pid.exists()
    assert not files.port.exists()
    assert files.password.is_file()


def test_stop_of_a_server_that_dies_while_stopping_succeeds(
    fake: Good, procs: Procs, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The server is alive when stop looks and a zombie when stop waits for it to go.
    info = start(fake, procs)
    resolve = os.path.realpath
    proc = f"/proc/{info.pid}/exe"
    reads: list[str] = []

    def zombie_after_term(path: str, *args: Any, **kwargs: Any) -> str:
        if str(path) == proc and reads:
            raise FileNotFoundError(2, "No such file or directory", proc)
        if str(path) == proc:
            reads.append(proc)
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(serve.os.path, "realpath", zombie_after_term)

    assert serve.stop(fake.layout, grace_s=5.0) is True
    assert not serve.files(fake.layout).pid.exists()


def no_sigkill(pid: int, signum: int) -> None:
    """A kill that never delivers SIGKILL, so a server that ignores SIGTERM does not stop."""
    if signum != signal.SIGKILL:
        os.killpg(pid, signum)


def test_stop_ends_the_member_the_server_started_and_one_that_ignores_term(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    member_file = tmp_path / "member"
    install_fake(tmp_path, monkeypatch, ignore_term=True, member_file=str(member_file))
    info = start(good, procs)
    member = int(member_file.read_text())
    try:
        assert serve.stop(good.layout, grace_s=0.2) is True
        procs.started[0].wait(timeout=5)
        assert wait_until_dead(member)
        assert info.pid == procs.started[0].pid
    finally:
        if alive(member):
            os.kill(member, signal.SIGKILL)


def test_stop_ends_a_member_that_ignores_term_after_the_server_obeyed_it(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    member_file = tmp_path / "member"
    install_fake(tmp_path, monkeypatch, member_file=str(member_file), member_ignores_term=True)
    start(good, procs)
    member = int(member_file.read_text())
    try:
        assert serve.stop(good.layout, grace_s=5.0) is True
        assert procs.started[0].wait(timeout=5) == -signal.SIGTERM  # the server obeyed TERM
        assert wait_until_dead(member)
    finally:
        if alive(member):
            os.kill(member, signal.SIGKILL)


def test_stop_keeps_the_files_of_a_server_that_does_not_stop(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake(tmp_path, monkeypatch, ignore_term=True)
    info = start(good, procs)
    monkeypatch.setattr(serve, "KILL_WAIT", 0.2)

    with pytest.raises(serve.ServeError, match=f"process {info.pid} did not stop"):
        serve.stop(good.layout, grace_s=0.2, kill=no_sigkill)

    files = serve.files(good.layout)
    assert files.pid.is_file()
    assert files.port.is_file()
    assert serve.running(good.layout) == info


def test_the_stop_command_reports_a_server_that_does_not_stop(
    good: Good,
    procs: Procs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_fake(tmp_path, monkeypatch, ignore_term=True)
    info = start(good, procs)
    monkeypatch.setattr(serve, "KILL_WAIT", 0.2)
    assert serve.stop.__kwdefaults__ is not None
    monkeypatch.setitem(serve.stop.__kwdefaults__, "kill", no_sigkill)
    monkeypatch.setitem(serve.stop.__kwdefaults__, "grace_s", 0.2)

    assert cli.main(["opencode", "serve", "stop"]) == 1

    assert f"process {info.pid} did not stop" in capsys.readouterr().err
    assert serve.running(good.layout) == info


def test_a_second_start_while_one_is_starting_is_refused(fake: Good, procs: Procs) -> None:
    lock = serve.files(fake.layout).lock
    lock.parent.mkdir(parents=True)
    lock.write_text(f"{os.getpid()}\n")

    with pytest.raises(serve.ServeError, match="a server is starting"):
        start(fake, procs)

    assert procs.started == []
    assert lock.read_text() == f"{os.getpid()}\n"


def test_a_stale_start_lock_is_replaced_and_released(fake: Good, procs: Procs) -> None:
    gone = subprocess.Popen(["true"])
    gone.wait()
    lock = serve.files(fake.layout).lock
    lock.parent.mkdir(parents=True)
    lock.write_text(f"{gone.pid}\n")

    info = start(fake, procs)

    assert serve.running(fake.layout) == info
    assert not lock.exists()


def _pidless_lock(layout: Any, age_s: float) -> Path:
    """A start lock with no pid in it (a crash between its creation and the pid write)."""
    lock = serve.files(layout).lock
    lock.parent.mkdir(parents=True)
    lock.write_text("")
    then = time.time() - age_s
    os.utime(lock, (then, then))
    return lock


def test_a_pidless_start_lock_older_than_the_wait_is_replaced(fake: Good, procs: Procs) -> None:
    lock = _pidless_lock(fake.layout, age_s=60.0)

    info = start(fake, procs, wait_s=5.0)

    assert serve.running(fake.layout) == info
    assert not lock.exists()


def test_a_fresh_pidless_start_lock_is_refused_and_named(fake: Good, procs: Procs) -> None:
    lock = _pidless_lock(fake.layout, age_s=0.0)

    with pytest.raises(serve.ServeError, match=f"a server is starting.*{re.escape(str(lock))}"):
        start(fake, procs, wait_s=5.0)

    assert procs.started == []
    assert lock.exists()


def test_a_live_holders_lock_is_never_stale_by_age(fake: Good, procs: Procs) -> None:
    lock = serve.files(fake.layout).lock
    lock.parent.mkdir(parents=True)
    lock.write_text(f"{os.getpid()}\n")
    then = time.time() - 3600
    os.utime(lock, (then, then))

    with pytest.raises(serve.ServeError, match=f"a server is starting.*{re.escape(str(lock))}"):
        start(fake, procs, wait_s=5.0)

    assert procs.started == []


def test_the_server_env_has_no_username(
    fake: Good, procs: Procs, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENCODE_SERVER_USERNAME", "someone")

    start(fake, procs)

    env = procs.envs[0]
    assert "OPENCODE_SERVER_USERNAME" not in env
    assert PASSWORD_SHAPE.fullmatch(env["OPENCODE_SERVER_PASSWORD"])


def test_read_password_reads_the_saved_password(fake: Good, procs: Procs) -> None:
    start(fake, procs)

    saved = serve.files(fake.layout).password.read_text().strip()
    assert serve.read_password(fake.layout) == saved


def test_read_password_names_a_missing_password(fake: Good) -> None:
    with pytest.raises(OpencodeError, match="cannot read the server password"):
        serve.read_password(fake.layout)


def test_start_times_out_with_log_path(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake(tmp_path, monkeypatch, mute=True)

    with pytest.raises(serve.ServeError) as caught:
        start(good, procs, wait_s=0.5)

    assert str(serve.files(good.layout).log) in str(caught.value)
    assert not serve.files(good.layout).pid.exists()
    assert not serve.files(good.layout).lock.exists()
    assert procs.started[0].wait(timeout=5) != 0


def test_a_server_that_exits_at_once_is_named_with_its_log(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake(tmp_path, monkeypatch, exit_at_once=True)
    log = serve.files(good.layout).log

    with pytest.raises(serve.ServeError, match=f"the server exited before it listened; see {log}"):
        start(good, procs)

    assert not serve.files(good.layout).lock.exists()


def test_explicit_port_in_use_is_named(fake: Good, procs: Procs) -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]

        with pytest.raises(serve.ServeError, match=f"port {port} in use"):
            start(fake, procs, port=port)
    assert procs.started == []


def test_status_says_stopped_without_a_server(fake: Good) -> None:
    assert serve.status(fake.layout) == ["stopped"]


def pm_session(code: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": f"ses_{code}",
        "title": f"pm-{code}",
        "metadata": {"coven": {"role": "pm", "code": code}},
        **extra,
    }


def test_status_lists_pm_sessions(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = [
        {"id": "ses_gm", "metadata": {"coven": {"role": "gm", "code": "gm"}}},
        pm_session("x1"),
        pm_session("x2", parentID="ses_x1"),
        {"id": "ses_plain", "title": "chat"},
    ]
    routes = {
        "/api/session": {"data": sessions, "cursor": LAST_CURSOR},
        "/api/session/active": {"data": {"ses_x1": {"type": "running"}}},
        "/api/session/ses_x1/permission": {"data": []},
    }
    install_fake(tmp_path, monkeypatch, routes=routes)
    info = start(good, procs)

    lines = serve.status(good.layout)

    assert lines[0] == f"running pid {info.pid} port {info.port}"
    assert len(lines) == 2
    assert "pm-x1" in lines[1]
    assert "busy" in lines[1]
    assert "ASK WAITING" not in lines[1]


@pytest.mark.parametrize(
    "case",
    [({}, "idle"), ({"ses_x1": {"type": "running"}}, "busy"), ({"ses_other": {}}, "idle")],
)
def test_status_reads_the_active_sessions_as_an_object_keyed_by_session_id(
    good: Good,
    procs: Procs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[dict[str, Any], str],
) -> None:
    active, word = case
    routes = {
        "/api/session": {"data": [pm_session("x1")], "cursor": LAST_CURSOR},
        "/api/session/active": {"data": active},
        "/api/session/ses_x1/permission": {"data": []},
    }
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert len(lines) == 2
    assert lines[1].split("  ")[:2] == ["pm-x1", word]


def test_status_says_why_when_the_active_sessions_are_not_an_object(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = {
        "/api/session": {"data": [pm_session("x1")], "cursor": LAST_CURSOR},
        "/api/session/active": {"data": [{"id": "ses_x1"}]},
        "/api/session/ses_x1/permission": {"data": []},
    }
    install_fake(tmp_path, monkeypatch, routes=routes)
    info = start(good, procs)

    assert serve.status(good.layout) == [
        f"running pid {info.pid} port {info.port}",
        "sessions unavailable: GET /api/session/active returned no data object",
    ]


def test_status_shows_a_waiting_ask(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = {
        "/api/session": {"data": [pm_session("x1", outcome="succeeded")], "cursor": LAST_CURSOR},
        "/api/session/active": {"data": {}},
        "/api/session/ses_x1/permission": {"data": [{"id": "per_42"}]},
    }
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert len(lines) == 2
    assert "idle" in lines[1]
    assert "ASK WAITING (bug)" in lines[1]
    assert "per_42" in lines[1]


@pytest.mark.parametrize(
    "case",
    [({"requestID": "req_7"}, "req_7"), ({"tool": "bash"}, "unknown id")],
)
def test_status_names_an_ask_by_its_request_id_or_says_it_has_none(
    good: Good,
    procs: Procs,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[dict[str, str], str],
) -> None:
    ask, shown = case
    routes = {
        "/api/session": {"data": [pm_session("x1")], "cursor": LAST_CURSOR},
        "/api/session/active": {"data": {}},
        "/api/session/ses_x1/permission": {"data": [ask]},
    }
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert f"ASK WAITING (bug) {shown}" in lines[1]


def paged_routes(*pages: tuple[str, list[dict[str, Any]], str | None]) -> dict[str, Any]:
    """The routes of a listing in pages: (request path, sessions, `cursor.next`) for each page."""
    routes: dict[str, Any] = {"/api/session/active": {"data": {}}}
    for path, sessions, after in pages:
        routes[path] = {"data": sessions, "cursor": {"previous": None, "next": after}}
        for session in sessions:
            routes[f"/api/session/{session['id']}/permission"] = {"data": []}
    return routes


def test_status_follows_the_cursor_to_the_page_that_has_none(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 2.3.2: a string `next` on every page with sessions, then an empty page whose `next` is null;
    # the cursor goes into the query encoded
    routes = paged_routes(
        ("/api/session", [pm_session("x1")], "c 1+"),
        ("/api/session?cursor=c+1%2B", [pm_session("x2")], "c2"),
        ("/api/session?cursor=c2", [], None),
    )
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert [line.split("  ")[0] for line in lines[1:]] == ["pm-x1", "pm-x2"]


def test_status_ends_the_walk_on_an_empty_next(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = paged_routes(("/api/session", [pm_session("x1")], ""))
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert len(lines) == 2
    assert "pm-x1" in lines[1]


def test_status_warns_only_when_the_page_cap_stops_the_walk(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a server whose every page says there is another one
    routes = paged_routes(
        ("/api/session", [pm_session("x1")], "again"),
        ("/api/session?cursor=again", [], "again"),
    )
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert len(lines) == 3
    assert "pm-x1" in lines[1]
    assert lines[2] == serve.MORE_SESSIONS
    assert serve.MAX_SESSION_PAGES == 20


def test_status_is_unavailable_when_a_later_page_fails(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    routes = paged_routes(("/api/session", [pm_session("x1")], "gone"))
    install_fake(tmp_path, monkeypatch, routes=routes)
    start(good, procs)

    lines = serve.status(good.layout)

    assert len(lines) == 2
    assert lines[1].startswith("sessions unavailable")


def test_run_refuses_while_server_runs(
    fake: Good, procs: Procs, capsys: pytest.CaptureFixture[str]
) -> None:
    start(fake, procs)

    assert cli.main(["opencode", "run"]) == 1

    assert "a coven server is running; use `coven opencode gm`" in capsys.readouterr().err


def test_the_command_starts_reports_and_stops_a_server(
    fake: Good, procs: Procs, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The command spawns with the default; swap it so teardown can reap what it starts.
    assert serve.start.__kwdefaults__ is not None
    monkeypatch.setitem(serve.start.__kwdefaults__, "spawn", procs.spawn)
    try:
        assert cli.main(["opencode", "serve", "start"]) == 0
        info = serve.running(fake.layout)
        assert info is not None
        assert capsys.readouterr().out == f"running pid {info.pid} port {info.port}\n"

        assert cli.main(["opencode", "serve", "status"]) == 0
        assert capsys.readouterr().out.startswith(f"running pid {info.pid} port {info.port}\n")
    finally:
        assert cli.main(["opencode", "serve", "stop"]) == 0

    assert capsys.readouterr().out == "stopped\n"
    assert serve.running(fake.layout) is None
    assert cli.main(["opencode", "serve", "stop"]) == 0
    assert capsys.readouterr().out == "no server was running\n"


def test_a_started_server_shares_its_log_with_the_plugins_writes(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake(tmp_path, monkeypatch, echo_requests=True)
    log = serve.files(good.layout).log
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("a line of an earlier run\n")

    info = start(good, procs)
    with log.open("ab") as plugin_writer:  # an undelivered notice
        plugin_writer.write(b"coven notice\n")
    password = serve.read_password(good.layout)
    http_json("GET", f"http://127.0.0.1:{info.port}/api/session", password)

    lines = log.read_text().splitlines()
    assert "a line of an earlier run" not in lines
    assert f"server listening on http://127.0.0.1:{info.port}" in lines
    assert lines.count("coven notice") == 1
    assert lines[-1] == "request /api/session"
    assert lines.index("coven notice") < len(lines) - 1


def test_a_term_while_start_waits_ends_the_server_group_and_goes_on_to_the_old_handler(
    good: Good, procs: Procs, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server has its own session: a TERM to coven would not reach it, so start's guard does."""
    member_file = tmp_path / "member"
    install_fake(tmp_path, monkeypatch, member_file=str(member_file))
    seen: list[tuple[bool, bool]] = []

    def old_handler(_signum: int, _frame: object) -> None:
        member = int(member_file.read_text())
        seen.append((wait_until_dead(member), wait_until_dead(procs.started[0].pid)))

    def answers(_port: int, _password: str) -> bool:
        if not seen:
            os.kill(os.getpid(), signal.SIGTERM)
        return True

    before = signal.signal(signal.SIGTERM, old_handler)
    monkeypatch.setattr(serve, "_answers", answers)
    try:
        start(good, procs)
        assert signal.getsignal(signal.SIGTERM) == old_handler
    finally:
        signal.signal(signal.SIGTERM, before)
    assert seen == [(True, True)]
