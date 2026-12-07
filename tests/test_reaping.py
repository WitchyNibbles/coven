"""The reaper: every process a test starts ends with the test, and the session proves it.

A leak is told apart by an environment marker: every descendant of a probe inherits it, so a
process that escaped the group (`setsid`, `nohup`) still carries it.
"""

import ctypes
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
import reaping

REAPING = Path(reaping.__file__).resolve()
PR_GET_CHILD_SUBREAPER = 37
MARK = "COVEN_REAPING_MARK"

# The lines that left 24,000 processes on 2026-12-07, and the ways a line gets out of its group.
PROBES = [
    "cat <(cat)",
    "sleep 30 & true",
    "setsid sleep 30 & true",
    "( setsid sh -c 'sleep 30' & ); true",
    "nohup sleep 30 >/dev/null 2>&1 & disown; true",
    "exec < <(echo x); true <(cat)",
]

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="the child subreaper is Linux only")


def marked(mark: str) -> list[int]:
    """The live processes that carry `mark` in their environment."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            environment = (entry / "environ").read_bytes()
            state = (entry / "stat").read_text().rpartition(")")[2].split()[0]
        except OSError:
            continue
        if f"{MARK}={mark}".encode() in environment.split(b"\0") and state != "Z":
            found.append(int(entry.name))
    return found


def wait_for_marked(mark: str, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not marked(mark) and time.monotonic() < deadline:
        time.sleep(0.02)


@pytest.fixture
def mark() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def clean_up(mark: str):
    """A test that fails halfway must not leave its `sleep 30` behind."""
    before = set(reaping.adopted())
    yield
    reaping.sweep(known=before)
    for pid in marked(mark):
        os.kill(pid, 9)


@linux_only
def test_the_session_made_this_process_a_child_subreaper() -> None:
    flag = ctypes.c_int(-1)
    libc = ctypes.CDLL(None)
    assert libc.prctl(PR_GET_CHILD_SUBREAPER, ctypes.byref(flag), 0, 0, 0) == 0
    assert flag.value == 1


def test_become_subreaper_says_whether_it_could(monkeypatch: pytest.MonkeyPatch) -> None:
    assert reaping.become_subreaper() is (sys.platform == "linux")
    monkeypatch.setattr(sys, "platform", "darwin")
    assert reaping.become_subreaper() is False


@pytest.mark.usefixtures("clean_up")
@pytest.mark.parametrize("line", PROBES)
def test_a_probe_line_leaves_no_process_behind(line: str, mark: str) -> None:
    before = set(reaping.adopted())
    runs = reaping.bash_proof([line], timeout=5.0, env={**os.environ, MARK: mark})
    assert [run.line for run in runs] == [line]
    assert runs[0].timed_out is False
    assert runs[0].returncode == 0
    assert marked(mark) == []
    assert set(reaping.adopted()) - before == set()


@pytest.mark.usefixtures("clean_up")
def test_the_probe_lines_run_in_real_bash_and_say_what_they_print(mark: str) -> None:
    runs = reaping.bash_proof(
        ["echo out; echo err >&2; exit 3", "echo $0"], env={**os.environ, MARK: mark}
    )
    assert (runs[0].returncode, runs[0].stdout, runs[0].stderr) == (3, "out\n", "err\n")
    assert runs[1].stdout == "bash\n"


@pytest.mark.usefixtures("clean_up")
def test_a_line_that_never_ends_times_out_and_is_reported(mark: str) -> None:
    started = time.monotonic()
    runs = reaping.bash_proof(
        ["echo before; sleep 30"], timeout=1.0, env={**os.environ, MARK: mark}
    )
    assert time.monotonic() - started < 3.0
    assert runs[0].timed_out is True
    assert runs[0].returncode is None
    assert runs[0].stdout == "before\n"
    assert marked(mark) == []


@pytest.mark.usefixtures("clean_up")
def test_run_reaped_gives_a_line_that_reads_stdin_an_empty_one(mark: str) -> None:
    done = reaping.run_reaped(
        ["bash", "-c", "cat; echo done"], timeout=5.0, env={**os.environ, MARK: mark}
    )
    assert (done.returncode, done.stdout) == (0, "done\n")


@pytest.mark.usefixtures("clean_up")
def test_run_reaped_writes_the_input_it_is_given(mark: str) -> None:
    done = reaping.run_reaped(["cat"], timeout=5.0, input="hello\n", env={**os.environ, MARK: mark})
    assert done.stdout == "hello\n"
    assert done.args == ["cat"]


@pytest.mark.usefixtures("clean_up")
def test_run_reaped_kills_a_member_that_outlives_its_leader(mark: str) -> None:
    done = reaping.run_reaped(
        ["bash", "-c", "sleep 30 & echo started"], timeout=5.0, env={**os.environ, MARK: mark}
    )
    assert done.stdout == "started\n"
    assert marked(mark) == []


@pytest.mark.usefixtures("clean_up")
def test_a_timeout_kills_a_grandchild_within_a_second_of_the_limit(mark: str) -> None:
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        reaping.run_reaped(
            ["bash", "-c", "echo up; sleep 30 & wait"],
            timeout=1.0,
            env={**os.environ, MARK: mark},
        )
    assert time.monotonic() - started < 2.0
    assert raised.value.output == "up\n"
    assert marked(mark) == []


@pytest.mark.usefixtures("clean_up")
def test_an_error_while_waiting_kills_the_group_then_propagates(
    monkeypatch: pytest.MonkeyPatch, mark: str
) -> None:
    original = subprocess.Popen.wait
    calls = []

    def interrupted(self: subprocess.Popen[str], timeout: float | None = None) -> int:
        calls.append(timeout)
        if len(calls) == 1:
            wait_for_marked(mark)  # the sleep is running when the interrupt comes
            assert marked(mark)
            raise KeyboardInterrupt
        return original(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        reaping.run_reaped(
            ["bash", "-c", "sleep 30 & wait"], timeout=5.0, env={**os.environ, MARK: mark}
        )
    assert marked(mark) == []


@linux_only
@pytest.mark.usefixtures("clean_up")
def test_sweep_leaves_a_child_it_was_told_is_known_and_takes_the_rest() -> None:
    child = subprocess.Popen(["sleep", "30"], stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        assert reaping.sweep(known={child.pid}) == []
        assert child.pid in reaping.adopted()
        assert reaping.sweep() == [child.pid]
        assert child.pid not in reaping.adopted()
    finally:
        child.kill()
        child.wait(timeout=5)


@linux_only
@pytest.mark.usefixtures("clean_up")
def test_sweep_repeats_until_a_grandchild_that_lost_its_parent_is_taken(mark: str) -> None:
    """The first pass takes `sh`; the `sleep` it started is adopted only then."""
    shell = subprocess.Popen(
        ["sh", "-c", "setsid sleep 30 & exec sleep 30"],
        stdin=subprocess.DEVNULL,
        env={**os.environ, MARK: mark},
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 3
        while len(marked(mark)) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(marked(mark)) == 2
        taken = reaping.sweep()
        assert shell.pid in taken
        assert marked(mark) == []
    finally:
        shell.kill()
        shell.wait(timeout=5)


@linux_only
def test_the_session_check_names_a_process_it_had_to_kill() -> None:
    before = set(reaping.adopted())
    leaked = subprocess.Popen(["sleep", "31"], stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        report = reaping.check_session(before)
        assert str(leaked.pid) in report
        assert "sleep 31" in report
        assert reaping.check_session(before) == ""
    finally:
        leaked.kill()
        leaked.wait(timeout=5)


def test_the_session_check_is_quiet_when_nothing_is_left() -> None:
    assert reaping.check_session(set(reaping.adopted())) == ""


@pytest.mark.usefixtures("clean_up")
def test_the_command_line_proves_lines_from_a_file(tmp_path: Path, mark: str) -> None:
    lines = tmp_path / "lines.json"
    lines.write_text(json.dumps(["echo one", "sleep 30 & echo two"]))
    done = reaping.run_reaped(
        [sys.executable, str(REAPING), "prove", str(lines)],
        timeout=20.0,
        env={**os.environ, MARK: mark},
    )
    assert done.returncode == 0, done.stderr
    runs = json.loads(done.stdout)
    assert [(run["line"], run["returncode"], run["stdout"], run["timed_out"]) for run in runs] == [
        ("echo one", 0, "one\n", False),
        ("sleep 30 & echo two", 0, "two\n", False),
    ]
    assert marked(mark) == []
