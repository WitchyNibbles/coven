"""The check's tool runner: every tool a stage starts ends with the stage.

`standard/` runs in other repos without the CLI package, so `check_stages.run_group` is its own
runner (rules 1-4 of `docs/specs/2026-12-07-no-orphans-design.md`). These cases run it directly,
then through `check.py` on a project whose test leaves a `sleep 30` behind.
"""

import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from reaping import wait_until_dead
from support import git, receipt

LEAKING_TEST = """\
import subprocess
from pathlib import Path


def test_leaves_a_child_running():
    child = subprocess.Popen(["sleep", "30"])
    Path({pid_file!r}).write_text(str(child.pid))
"""
# How long the member a tool leaves behind, and the test that hangs, would run if nothing stopped
# them. The bounds below are built from these, so each says what the broken call waits for.
MEMBER_SLEEP = 30
HANG_SECONDS = 30
SLEEPING_TEST = f"import time\n\n\ndef test_hangs():\n    time.sleep({HANG_SECONDS})\n"


@pytest.fixture
def started() -> Iterator[list[int]]:
    """The pids a test started, killed at the end so a failing test leaves no `sleep 30`."""
    pids: list[int] = []
    yield pids
    for pid in pids:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


def test_a_tool_gets_both_streams_and_its_exit_code(check_stages: ModuleType, tmp_path: Path):
    done = check_stages.run_group(
        ["sh", "-c", "echo out; echo err >&2; exit 3"], cwd=tmp_path, stage="lint"
    )
    assert (done.returncode, done.stdout, done.stderr) == (3, "out\n", "err\n")


def test_a_tool_reads_dev_null_or_the_input_it_is_given(check_stages: ModuleType, tmp_path: Path):
    reads = ["sh", "-c", "readlink /proc/self/fd/0; cat; echo done"]
    assert check_stages.run_group(reads, cwd=tmp_path, stage="lint").stdout == "/dev/null\ndone\n"
    fed = check_stages.run_group(["cat"], cwd=tmp_path, stage="lint", input="hello\n")
    assert fed.stdout == "hello\n"


def test_a_tool_leads_its_own_session(check_stages: ModuleType, tmp_path: Path):
    code = "import os; print(os.getpid() == os.getpgrp() == os.getsid(0))"
    done = check_stages.run_group([sys.executable, "-I", "-c", code], cwd=tmp_path, stage="lint")
    assert done.stdout == "True\n"


def test_a_child_the_tool_leaves_running_is_killed(
    check_stages: ModuleType, tmp_path: Path, started: list[int]
):
    began = time.monotonic()
    done = check_stages.run_group(
        ["sh", "-c", f"sleep {MEMBER_SLEEP} & echo $!"], cwd=tmp_path, stage="tests"
    )
    member = int(done.stdout)
    started.append(member)
    # Wall-clock, bounded by the member's own sleep, not by how fast the machine runs: a call that
    # waits for the member (a read it holds open, or a wait for the group to empty) takes the
    # whole MEMBER_SLEEP, so half of it separates that from a call that reads and goes. CPU time
    # cannot tell: the call is asleep either way.
    assert time.monotonic() - began < MEMBER_SLEEP / 2
    assert wait_until_dead(member)


def test_a_stage_over_the_timeout_is_stopped_with_a_message_naming_it(
    check_stages: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started: list[int]
):
    monkeypatch.setenv("COVEN_CHECK_STAGE_TIMEOUT", "1")
    began = time.monotonic()
    done = check_stages.run_group(
        ["sh", "-c", f"sleep {MEMBER_SLEEP} & echo $!; wait"], cwd=tmp_path, stage="types"
    )
    member = int(done.stdout.split()[0])
    started.append(member)
    # Wall-clock, bounded by the waits a broken call sits through, not by how fast the machine
    # runs: a call that waits for the member takes its MEMBER_SLEEP, and one whose group kill fails
    # waits out REAP_SECONDS for the leader after the 1 s timeout. Either takes at least
    # timeout + REAP_SECONDS. CPU time cannot tell: the call is asleep.
    assert time.monotonic() - began < 1.0 + check_stages.REAP_SECONDS
    assert done.returncode == check_stages.STAGE_TIMED_OUT
    assert "types: stopped after 1 s (COVEN_CHECK_STAGE_TIMEOUT)" in done.stderr
    assert wait_until_dead(member)


@pytest.mark.parametrize(
    ("value", "seconds"),
    [(None, 3600.0), ("", 3600.0), ("90", 90.0), ("0.5", 0.5)],
)
def test_the_stage_timeout_is_an_hour_unless_the_environment_gives_a_number(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch, value: str | None, seconds: float
):
    if value is None:
        monkeypatch.delenv("COVEN_CHECK_STAGE_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("COVEN_CHECK_STAGE_TIMEOUT", value)
    assert check_stages.stage_timeout() == seconds


def test_an_interrupt_kills_the_group_then_propagates(
    check_stages: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    started: list[int],
):
    original = subprocess.Popen.wait
    seen: list[int] = []

    def interrupted(self: subprocess.Popen[Any], timeout: float | None = None) -> int:
        if not seen:
            seen.append(self.pid)
            raise KeyboardInterrupt
        return original(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        check_stages.run_group(["sh", "-c", "sleep 30 & wait"], cwd=tmp_path, stage="tests")
    monkeypatch.undo()
    started.append(seen[0])
    assert wait_until_dead(seen[0])


def test_a_program_that_is_not_there_raises_oserror(check_stages: ModuleType, tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        check_stages.run_group(["coven-no-such-tool"], cwd=tmp_path, stage="lint")


def test_the_tests_stage_leaves_no_child_the_test_started(
    run_check, py_project: Path, tmp_path: Path, started: list[int]
):
    pid_file = tmp_path / "child.pid"
    (py_project / "tests/test_leak.py").write_text(LEAKING_TEST.format(pid_file=str(pid_file)))
    git(py_project, "add", "-A")
    out = run_check(py_project, "fast", "tests/test_leak.py")
    child = int(pid_file.read_text())
    started.append(child)
    assert receipt(out).startswith("CHECK fast exit=")
    assert wait_until_dead(child)


def test_a_hung_tests_stage_is_stopped_and_named(run_check, py_project: Path):
    (py_project / "tests/test_hang.py").write_text(SLEEPING_TEST)
    git(py_project, "add", "-A")
    began = time.monotonic()
    out = run_check(
        py_project, "fast", "tests/test_hang.py", env={"COVEN_CHECK_STAGE_TIMEOUT": "2"}
    )
    # Wall-clock, bounded by the hang, not by how fast the machine runs: a stage that is not
    # stopped (no timeout) runs to the end of the test's HANG_SECONDS sleep, and the check's own
    # startup comes on top, so it always takes longer than that. The right run is the 2 s timeout
    # plus that startup, a tenth of the bound. CPU time cannot tell: the call is asleep.
    assert time.monotonic() - began < HANG_SECONDS
    assert "tests: stopped after 2 s (COVEN_CHECK_STAGE_TIMEOUT)" in out.stdout
    assert out.returncode == 1
    assert " tests=fail " in receipt(out)
