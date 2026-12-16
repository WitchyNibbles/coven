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
            state = (entry / "stat").read_bytes().rpartition(b")")[2].split()[0]
        except (OSError, ValueError, IndexError):
            continue
        if f"{MARK}={mark}".encode() in environment.split(b"\0") and state != b"Z":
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
    # Wall-clock, bounded by the hangs this test sets up: a call that waits for the line takes its
    # 30 s sleep, and one whose group kill fails waits out the REAP_SECONDS grace, so either takes
    # at least timeout + REAP_SECONDS. CPU time cannot tell: both wait asleep.
    timeout = 1.0
    started = time.monotonic()
    runs = reaping.bash_proof(
        ["echo before; sleep 30"], timeout=timeout, env={**os.environ, MARK: mark}
    )
    assert time.monotonic() - started < timeout + reaping.REAP_SECONDS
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
def test_a_timeout_kills_a_grandchild_without_waiting_for_it(mark: str) -> None:
    # Wall-clock, bounded by the hangs this test sets up, not by how fast the machine runs: a
    # call that waits for the grandchild takes its 30 s sleep, and one whose group kill fails
    # waits out the REAP_SECONDS grace, so either takes at least timeout + REAP_SECONDS. CPU time
    # cannot tell: both wait asleep (30 s of wall time measured 0.01 s of CPU).
    timeout = 1.0
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        reaping.run_reaped(
            ["bash", "-c", "echo up; sleep 30 & wait"],
            timeout=timeout,
            env={**os.environ, MARK: mark},
        )
    assert time.monotonic() - started < timeout + reaping.REAP_SECONDS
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
    before = set(reaping.children())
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
        taken = reaping.sweep(known=before)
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


def test_the_session_check_waits_for_a_killed_process_that_is_still_dying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A SIGKILLed process shows as running for a moment before it is a zombie: not a leak."""
    states = iter(["S", "S", "R"])
    dying = 424243
    kills: list[int] = []

    def children() -> dict[int, str]:
        return {dying: next(states, "Z")}

    monkeypatch.setattr(reaping, "children", children)
    monkeypatch.setattr(os, "kill", lambda pid, _signum: kills.append(pid))
    assert reaping.check_session(frozenset()) == ""
    assert kills == []


def test_the_session_check_gives_up_on_a_process_that_stays_alive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(reaping, "children", lambda: {424244: "S"})
    monkeypatch.setattr(reaping, "DYING_SECONDS", 0.05)
    monkeypatch.setattr(os, "kill", lambda _pid, _signum: None)
    monkeypatch.setattr(reaping, "reap", lambda _pid: True)
    monkeypatch.setattr(reaping, "MAX_ROUNDS", 1)
    assert "424244" in reaping.check_session(frozenset())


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


FRESH = """
import sys
sys.path.insert(0, sys.argv[1])
import reaping
"""


def run_fresh(code: str) -> str:
    """Run `code` in a fresh `python3 -I` that imports reaping, its stdin a pipe held open.

    That is how a harness starts a probe: stdin never reaches EOF. Returns what it printed.
    """
    child = subprocess.Popen(
        [sys.executable, "-I", "-c", FRESH + code, str(REAPING.parent)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        out, _ = child.communicate(timeout=30)  # the pipe stays open: stdin is not closed
    finally:
        reaping.kill_group(child.pid)
        child.wait(timeout=10)
        if child.stdin:
            child.stdin.close()
    assert child.returncode == 0, out
    return out


def test_the_line_reads_dev_null_although_the_callers_stdin_stays_open() -> None:
    """The caller's stdin is an open pipe; run_reaped must still give the line /dev/null."""
    out = run_fresh(
        """
import json
runs = reaping.bash_proof(["readlink /proc/self/fd/0"], timeout=4.0)
print(json.dumps([(run.returncode, run.stdout, run.timed_out) for run in runs]))
"""
    )
    assert json.loads(out.splitlines()[-1]) == [[0, "/dev/null\n", False]]


@linux_only
def test_run_reaped_makes_its_own_process_a_subreaper() -> None:
    out = run_fresh(
        """
import ctypes
reaping.run_reaped(["true"], timeout=5.0)
flag = ctypes.c_int(-1)
ctypes.CDLL(None).prctl(37, ctypes.byref(flag), 0, 0, 0)
print(flag.value)
"""
    )
    assert out.strip() == "1"


@linux_only
@pytest.mark.usefixtures("clean_up")
def test_a_process_with_a_name_that_is_not_utf8_does_not_break_the_reaper(mark: str) -> None:
    code = (
        "import ctypes, time; ctypes.CDLL(None).prctl(15, b'\\xff\\xfe_x', 0, 0, 0); "
        "print('named', flush=True); time.sleep(30)"
    )
    odd = subprocess.Popen(
        [sys.executable, "-I", "-c", code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, MARK: mark},
        start_new_session=True,
    )
    try:
        assert odd.stdout is not None
        assert odd.stdout.readline() == "named\n"
        assert b"\xff\xfe_x" in Path(f"/proc/{odd.pid}/stat").read_bytes()
        assert reaping.children()[odd.pid] in {"S", "R"}
        assert odd.pid in reaping.adopted()
        assert odd.pid in marked(mark)
        done = reaping.run_reaped(["echo", "fine"], timeout=5.0)
        assert done.stdout == "fine\n"
        assert reaping.sweep(known={odd.pid}) == []
    finally:
        odd.kill()
        odd.wait(timeout=5)
        if odd.stdout:
            odd.stdout.close()


class Boom(Exception):
    pass


@pytest.mark.usefixtures("clean_up")
def test_a_failed_wait_after_the_kill_does_not_hide_the_first_error(
    monkeypatch: pytest.MonkeyPatch, mark: str
) -> None:
    calls: list[float | None] = []

    def failing(self: subprocess.Popen[str], timeout: float | None = None) -> int:
        calls.append(timeout)
        if len(calls) == 1:
            raise Boom  # the error the caller must see
        raise subprocess.TimeoutExpired("sleep", timeout or 0.0)  # the wait after the kill

    monkeypatch.setattr(subprocess.Popen, "wait", failing)
    with pytest.raises(Boom):
        reaping.run_reaped(["sleep", "30"], timeout=5.0, env={**os.environ, MARK: mark})
    assert len(calls) == 2
    monkeypatch.undo()
    assert marked(mark) == []


def test_reap_says_when_it_gives_up(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(reaping, "REAP_SECONDS", 0.05)
    monkeypatch.setattr(os, "waitpid", lambda _pid, _flags: (0, 0))
    assert reaping.reap(424242) is False
    assert "424242" in capsys.readouterr().err
