"""The app-server client, against a fake server script: no test starts Codex."""

import json
import os
import signal
import sys
import textwrap
import time
from collections.abc import Mapping
from pathlib import Path

import pytest
from reaping import wait_until_dead
from support import REPO

from coven import paths
from coven.codex.app_server import AppServerError, app_server

SECRET = "token-from-an-unrelated-config"

PRELUDE = """\
import json, os, select, signal, subprocess, sys, time

# Every fake ends itself, so a client with no deadline fails its test within seconds where a silent
# or chattering fake would hold the suite. It then gets the wrong message, except when it was
# blocked in a write: the test of that one times itself.
signal.alarm(8)

def receive():
    return json.loads(sys.stdin.readline())

def say(message):
    print(json.dumps(message), flush=True)

def handshake():
    say({"id": receive()["id"], "result": {}})
    receive()
"""


def fake(folder: Path, body: str) -> list[str]:
    """The argv of a server that runs `body` after the shared receive, say and handshake."""
    script = folder / "fake_app_server.py"
    script.write_text(PRELUDE + textwrap.dedent(body))
    return [sys.executable, "-I", str(script)]


def ask(
    argv: list[str],
    folder: Path,
    params: Mapping[str, object] | None = None,
    timeout: float = 10,
) -> dict[str, object]:
    with app_server(argv, cwd=folder, env=os.environ, timeout=timeout) as server:
        return server.call("hooks/list", params)


def test_a_call_returns_its_result(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        handshake()
        request = receive()
        say({"method": "thread/started", "params": {}})
        data = [] if request["params"] == {"cwds": ["/w"]} else ["wrong params"]
        say({"id": request["id"], "result": {"data": data}})
        """,
    )
    assert ask(argv, tmp_path, {"cwds": ["/w"]}) == {"data": []}


def test_it_initializes_before_the_first_call(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        first = receive()
        say({"id": first["id"], "result": {}})
        second, third = receive(), receive()
        say({"id": third["id"], "result": {"seen": [first, second, third]}})
        """,
    )
    version = json.loads((REPO / ".claude-plugin/plugin.json").read_text())["version"]
    assert ask(argv, tmp_path)["seen"] == [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "clientInfo": {"name": "coven", "title": "Coven", "version": version},
                "capabilities": {"experimentalApi": True},
            },
        },
        {"method": "initialized"},
        {"id": 2, "method": "hooks/list"},
    ]


def test_it_starts_the_server_in_the_folder_with_the_environment(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        handshake()
        say({"id": receive()["id"], "result": {"cwd": os.getcwd(), "probe": os.environ["PROBE"]}})
        """,
    )
    with app_server(argv, cwd=tmp_path, env={"PROBE": "kept"}) as server:
        result = server.call("hooks/list")
    assert result == {"cwd": str(tmp_path.resolve()), "probe": "kept"}


def test_stdin_stays_open_until_the_answer(tmp_path: Path) -> None:
    # The fake waits a moment for end of file on stdin, and gives no answer if it comes.
    argv = fake(
        tmp_path,
        """
        handshake()
        request = receive()
        if not select.select([sys.stdin], [], [], 0.2)[0]:
            say({"id": request["id"], "result": {"open": True}})
        """,
    )
    assert ask(argv, tmp_path) == {"open": True}


def test_lines_that_are_not_the_answer_are_skipped(tmp_path: Path) -> None:
    # Junk, JSON that is no object, nesting too deep to decode, a byte that is not UTF-8, another
    # id, `true` (which equals 1 in Python), and a request of the server's own with the same id.
    argv = fake(
        tmp_path,
        """
        handshake()
        number = receive()["id"]
        print("starting up")
        print("[1, 2]")
        print("[" * 100_000)
        sys.stdout.flush()
        os.write(1, b"\\xff\\n")
        say({"id": 99, "result": {"wrong": "id"}})
        say({"id": float(number), "result": {"wrong": "type of id"}})
        say({"id": number, "method": "approval/request", "params": {}})
        say({"id": number, "result": {"right": True}})
        """,
    )
    assert ask(argv, tmp_path) == {"right": True}


def test_an_answer_split_over_two_writes_is_read(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        handshake()
        answer = json.dumps({"id": receive()["id"], "result": {"long": "x" * 200_000}})
        os.write(1, answer[:10].encode())
        time.sleep(0.05)
        print(answer[10:], flush=True)
        """,
    )
    assert ask(argv, tmp_path) == {"long": "x" * 200_000}


def test_a_server_that_writes_a_lot_to_stderr_does_not_block(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        sys.stderr.write("noise\\n" * 500_000)
        sys.stderr.flush()
        handshake()
        say({"id": receive()["id"], "result": {}})
        """,
    )
    assert ask(argv, tmp_path) == {}


@pytest.mark.parametrize(
    ("error", "ending"),
    [
        pytest.param(
            {"code": -32601, "message": SECRET, "data": SECRET}, "with error -32601", id="code"
        ),
        pytest.param({"code": True, "message": SECRET}, "with an error", id="bool-code"),
        pytest.param({"code": SECRET}, "with an error", id="text-code"),
        pytest.param({"code": 1.5}, "with an error", id="float-code"),
        pytest.param({"message": SECRET}, "with an error", id="no-code"),
        pytest.param(SECRET, "with an error", id="no-object"),
    ],
)
def test_an_error_answer_gives_the_method_and_only_the_code(
    tmp_path: Path, error: object, ending: str
) -> None:
    argv = fake(
        tmp_path,
        f"""
        handshake()
        say({{"id": receive()["id"], "error": json.loads({json.dumps(error)!r})}})
        """,
    )
    with pytest.raises(AppServerError) as caught:
        ask(argv, tmp_path)
    assert str(caught.value) == f"codex app-server answered hooks/list {ending}"


def test_a_result_that_is_not_an_object_is_an_error(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        f"""
        handshake()
        say({{"id": receive()["id"], "result": ["{SECRET}"]}})
        """,
    )
    with pytest.raises(AppServerError, match="hooks/list") as caught:
        ask(argv, tmp_path)
    assert SECRET not in str(caught.value)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("handshake()\ntime.sleep(30)", id="silent"),
        pytest.param("handshake()\nos.write(1, b'{\"id\": 2,')\ntime.sleep(30)", id="half-a-line"),
        pytest.param(
            "handshake()\nsay({'id': 99, 'result': {}})\ntime.sleep(30)", id="only-a-wrong-id"
        ),
        pytest.param("handshake()\nwhile True:\n    print('junk')", id="endless-junk"),
    ],
)
def test_a_server_that_gives_no_answer_runs_out_of_time(tmp_path: Path, body: str) -> None:
    with pytest.raises(AppServerError, match="did not answer hooks/list"):
        ask(fake(tmp_path, body), tmp_path, timeout=4)


def test_a_server_that_never_reads_runs_out_of_time(tmp_path: Path) -> None:
    # The params are far larger than a pipe holds, so a blocking write would never return.
    argv = fake(tmp_path, "handshake()\ntime.sleep(30)")
    started = time.monotonic()
    with pytest.raises(AppServerError, match="did not answer hooks/list"):
        ask(argv, tmp_path, {"cwds": ["x" * 2_000_000]}, timeout=4)
    # A blocking write lasts until the fake ends itself, after 8 s, and then says the same.
    assert time.monotonic() - started < 7


def test_the_timeout_covers_the_whole_block(tmp_path: Path) -> None:
    # Each answer takes 3 s: either one fits in 5 s, the two together never do.
    argv = fake(
        tmp_path,
        """
        handshake()
        for _ in range(2):
            request = receive()
            time.sleep(3)
            say({"id": request["id"], "result": {}})
        """,
    )
    with app_server(argv, cwd=tmp_path, env=os.environ, timeout=5) as server:
        assert server.call("first/call") == {}
        with pytest.raises(AppServerError, match="did not answer second/call.*whole"):
            server.call("second/call")


def test_a_server_that_ends_early_is_reported_with_its_exit_status(tmp_path: Path) -> None:
    argv = fake(tmp_path, "handshake()\nreceive()\nsys.exit(3)")
    ending = r"ended before it answered hooks/list \(exit status 3\)"
    with pytest.raises(AppServerError, match=ending):
        ask(argv, tmp_path)


def test_a_server_that_ended_before_the_next_call_is_reported(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        handshake()
        say({"id": receive()["id"], "result": {"pid": os.getpid()}})
        sys.exit(4)
        """,
    )
    ending = r"stopped reading at second/call \(exit status 4\)"
    with app_server(argv, cwd=tmp_path, env=os.environ) as server:
        pid = server.call("first/call")["pid"]
        assert isinstance(pid, int)
        assert wait_until_dead(pid)
        with pytest.raises(AppServerError, match=ending):
            server.call("second/call")


def test_a_server_that_ended_and_left_its_output_open_is_reported(tmp_path: Path) -> None:
    # The child holds stdout, so no end of file arrives and the time runs out.
    argv = fake(tmp_path, "handshake()\nreceive()\nsubprocess.Popen(['sleep', '8'])\nsys.exit(3)")
    ending = r"did not answer hooks/list.*\(exit status 3\)"
    with pytest.raises(AppServerError, match=ending):
        ask(argv, tmp_path, timeout=4)


def test_a_server_that_closed_its_stdin_is_an_error(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        request = receive()
        os.close(0)
        say({"id": request["id"], "result": {}})
        time.sleep(30)
        """,
    )
    with pytest.raises(AppServerError, match="stopped reading at initialized$"):
        ask(argv, tmp_path, timeout=3)


def test_a_server_that_cannot_start_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(AppServerError, match="could not start"):
        ask([str(tmp_path / "no-such-codex")], tmp_path)


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param("", id="obeys-term"),
        pytest.param("signal.signal(signal.SIGTERM, signal.SIG_IGN)", id="ignores-term"),
    ],
)
def test_no_process_is_left(tmp_path: Path, setup: str) -> None:
    pids = tmp_path / "pids"
    argv = fake(
        tmp_path,
        f"""
        {setup}
        child = subprocess.Popen(["sleep", "30"])
        with open({str(pids)!r}, "w") as file:
            file.write(f"{{os.getpid()}} {{child.pid}}")
        handshake()
        say({{"id": receive()["id"], "result": {{}}}})
        time.sleep(30)
        """,
    )
    ask(argv, tmp_path)
    server, child = (int(pid) for pid in pids.read_text().split())
    assert wait_until_dead(server)
    assert wait_until_dead(child)


def test_a_call_after_the_block_writes_nowhere(tmp_path: Path) -> None:
    argv = fake(tmp_path, "handshake()\ntime.sleep(30)")
    with app_server(argv, cwd=tmp_path, env=os.environ) as server:
        pass
    # These take the descriptor numbers the closed pipes had.
    others = [(tmp_path / f"other{number}").open("w+") for number in range(4)]
    try:
        with pytest.raises(ValueError, match="closed"):
            server.call("hooks/list")
    finally:
        for other in others:
            other.close()
    assert [(tmp_path / f"other{number}").read_text() for number in range(4)] == [""] * 4


def test_a_term_to_coven_ends_the_server_too(tmp_path: Path) -> None:
    argv = fake(
        tmp_path,
        """
        handshake()
        say({"id": receive()["id"], "result": {"pid": os.getpid()}})
        time.sleep(30)
        """,
    )
    received: list[int] = []
    previous = signal.signal(signal.SIGTERM, lambda number, frame: received.append(number))
    try:
        with app_server(argv, cwd=tmp_path, env=os.environ) as server:
            pid = server.call("hooks/list")["pid"]
            assert isinstance(pid, int)
            os.kill(os.getpid(), signal.SIGTERM)
            assert wait_until_dead(pid)
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert received == [signal.SIGTERM]


@pytest.mark.parametrize(
    "manifest",
    [
        pytest.param(None, id="missing"),
        pytest.param("{", id="not-json"),
        pytest.param("{}", id="no-version"),
    ],
)
def test_no_readable_version_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: str | None
) -> None:
    if manifest is not None:
        (tmp_path / ".claude-plugin").mkdir()
        (tmp_path / ".claude-plugin/plugin.json").write_text(manifest)
    monkeypatch.setattr(paths, "root", lambda: tmp_path)
    with pytest.raises(AppServerError, match="coven's version"):
        ask(fake(tmp_path, ""), tmp_path)
