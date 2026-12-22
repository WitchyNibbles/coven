"""support.load_module: the by-path loader the tests share. Everything happens under tmp_path."""

import gc
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest
import support
from reaping import wait_until_dead
from support import cpu_clock, load_module

NAME = "coven_test_support_subject"


def write_module(folder: Path, source: str) -> Path:
    path = folder / "subject.py"
    path.write_text(source, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def forget_subject(monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever a test registers under NAME is removed again when it ends."""
    monkeypatch.setitem(sys.modules, NAME, ModuleType("placeholder"))
    monkeypatch.delitem(sys.modules, NAME)


def test_it_returns_the_module_the_file_defines(tmp_path: Path) -> None:
    module = load_module(write_module(tmp_path, "ANSWER = 42\n"), NAME)
    assert (module.__name__, module.ANSWER) == (NAME, 42)


def test_it_does_not_register_the_module_by_default(tmp_path: Path) -> None:
    load_module(write_module(tmp_path, "ANSWER = 42\n"), NAME)
    assert NAME not in sys.modules


def test_register_puts_the_module_in_sys_modules_before_it_runs(tmp_path: Path) -> None:
    source = "import sys\nSEEN = sys.modules.get(__name__)\n"
    module = load_module(write_module(tmp_path, source), NAME, register=True)
    assert sys.modules[NAME] is module
    assert module.SEEN is module


def test_a_path_the_module_inserts_stays_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    source = f"import sys\nsys.path.insert(0, {str(tmp_path)!r})\n"
    load_module(write_module(tmp_path, source), NAME)
    assert sys.path[0] == str(tmp_path)


def test_restore_path_puts_sys_path_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = list(sys.path)
    source = f"import sys\nsys.path.insert(0, {str(tmp_path)!r})\n"
    load_module(write_module(tmp_path, source), NAME, restore_path=True)
    assert sys.path == before


def test_no_bytecode_is_written_next_to_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    load_module(write_module(tmp_path, "ANSWER = 42\n"), NAME)
    assert not (tmp_path / "__pycache__").exists()


def test_the_bytecode_flag_is_back_after_a_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    load_module(write_module(tmp_path, "ANSWER = 42\n"), NAME)
    assert sys.dont_write_bytecode is False


def test_the_bytecode_flag_is_back_after_a_module_that_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    with pytest.raises(RuntimeError, match="no good"):
        load_module(write_module(tmp_path, 'raise RuntimeError("no good")\n'), NAME)
    assert sys.dont_write_bytecode is False


def test_the_path_is_back_after_a_module_that_fails_with_restore_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "path", list(sys.path))
    before = list(sys.path)
    source = f'import sys\nsys.path.insert(0, {str(tmp_path)!r})\nraise RuntimeError("no good")\n'
    with pytest.raises(RuntimeError, match="no good"):
        load_module(write_module(tmp_path, source), NAME, restore_path=True)
    assert sys.path == before


def test_a_file_that_cannot_be_a_module_is_an_import_error(tmp_path: Path) -> None:
    with pytest.raises(ImportError, match="cannot load"):
        load_module(tmp_path / "subject.txt", NAME)


# support.npm_ci: the one place the tests run `npm`

FAKE_NPM = """#!/bin/sh
sleep 30 &
echo $! > "$NPM_MEMBER"
readlink /proc/self/fd/0 > "$NPM_STDIN"
{ending}
"""


def fake_npm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str) -> tuple[Path, Path]:
    """A first `npm` on PATH that leaves a `sleep 30` and then `ending`; its fixture and target folders."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "npm"
    script.write_text(FAKE_NPM.format(ending=ending))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("NPM_MEMBER", str(tmp_path / "member.txt"))
    monkeypatch.setenv("NPM_STDIN", str(tmp_path / "stdin.txt"))
    fixture, target = tmp_path / "fixture", tmp_path / "installed"
    fixture.mkdir()
    target.mkdir()
    for name in ("package.json", "package-lock.json"):
        (fixture / name).write_text("{}")
    return fixture, target


def test_npm_ci_reads_dev_null_and_leaves_no_child_the_install_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture, home = fake_npm(tmp_path, monkeypatch, "exit 0")
    support.npm_ci(fixture, home)
    assert (tmp_path / "stdin.txt").read_text().strip() == "/dev/null"
    assert wait_until_dead(int((tmp_path / "member.txt").read_text()))


def test_npm_ci_that_fails_reports_the_end_of_its_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture, home = fake_npm(tmp_path, monkeypatch, "echo broken >&2; exit 1")
    with pytest.raises(pytest.fail.Exception, match="npm ci failed: broken"):
        support.npm_ci(fixture, home)
    assert wait_until_dead(int((tmp_path / "member.txt").read_text()))


def test_npm_ci_that_hangs_is_stopped_and_fails_the_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture, home = fake_npm(tmp_path, monkeypatch, "wait")
    monkeypatch.setattr(support, "NPM_CI_TIMEOUT", 1.0)
    with pytest.raises(pytest.fail.Exception, match=r"npm ci did not finish in 1 s"):
        support.npm_ci(fixture, home)
    assert wait_until_dead(int((tmp_path / "member.txt").read_text()))


# support.git: the helper every test uses to build a repo

FAKE_GIT = """#!/bin/sh
sleep 30 &
echo $! > "$NPM_MEMBER"
readlink /proc/self/fd/0 > "$NPM_STDIN"
echo "$@"
{ending}
"""


def fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    bin_dir = tmp_path / "gitbin"
    bin_dir.mkdir()
    script = bin_dir / "git"
    script.write_text(FAKE_GIT.format(ending=ending))
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("NPM_MEMBER", str(tmp_path / "member.txt"))
    monkeypatch.setenv("NPM_STDIN", str(tmp_path / "stdin.txt"))


def test_git_helper_reads_dev_null_returns_stdout_and_leaves_no_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_git(tmp_path, monkeypatch, "exit 0")
    assert support.git(tmp_path, "status", "-s") == "status -s\n"
    assert (tmp_path / "stdin.txt").read_text().strip() == "/dev/null"
    assert wait_until_dead(int((tmp_path / "member.txt").read_text()))


def test_git_helper_raises_called_process_error_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_git(tmp_path, monkeypatch, "exit 3")
    with pytest.raises(subprocess.CalledProcessError) as raised:
        support.git(tmp_path, "commit")
    assert raised.value.returncode == 3
    assert wait_until_dead(int((tmp_path / "member.txt").read_text()))


def test_git_helper_that_hangs_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_git(tmp_path, monkeypatch, "wait")
    monkeypatch.setattr(support, "GIT_TIMEOUT", 1.0)
    with pytest.raises(subprocess.TimeoutExpired):
        support.git(tmp_path, "fetch")
    assert wait_until_dead(int((tmp_path / "member.txt").read_text()))


# support.best_time: the one timer the speed tests share.


def fake_clock(monkeypatch: pytest.MonkeyPatch, durations: list[float]) -> None:
    """Make `support.cpu_seconds` read a start and an end that are `durations[i]` apart for the
    i-th call, so a test needs no real work."""
    readings = iter([reading for d in durations for reading in (0.0, d)])
    monkeypatch.setattr(support, "cpu_seconds", lambda: next(readings))


def test_best_time_is_the_shortest_of_the_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_clock(monkeypatch, [5.0, 2.0, 9.0])
    assert support.best_time(lambda: None) == 2.0


def test_best_time_calls_the_function_once_for_each_run(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_clock(monkeypatch, [1.0] * 5)
    calls: list[int] = []
    support.best_time(lambda: calls.append(1), runs=5)
    assert len(calls) == 5


def test_best_time_runs_three_times_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_clock(monkeypatch, [1.0] * 3)
    calls: list[int] = []
    support.best_time(lambda: calls.append(1))
    assert len(calls) == 3


def test_best_time_does_not_count_time_spent_waiting() -> None:
    assert support.best_time(lambda: time.sleep(0.3), runs=1) < 0.15


def test_best_time_pauses_the_collector_during_the_call() -> None:
    states: list[bool] = []
    support.best_time(lambda: states.append(gc.isenabled()), runs=1)
    assert states == [False]


@pytest.mark.parametrize("enabled", [True, False])
def test_cpu_clock_pauses_the_collector_in_the_block_and_restores_it_after(
    enabled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gc, "isenabled", lambda: enabled)  # what the block saw before it
    states: list[bool] = []
    monkeypatch.setattr(gc, "enable", lambda: states.append(True))
    monkeypatch.setattr(gc, "disable", lambda: states.append(False))
    with cpu_clock():
        pass
    assert states == ([False, True] if enabled else [False])


def test_cpu_clock_restores_the_collector_when_the_block_raises() -> None:
    def fail_inside() -> None:
        with cpu_clock():
            raise RuntimeError("the block fails")

    assert gc.isenabled()
    with pytest.raises(RuntimeError):
        fail_inside()
    assert gc.isenabled()


def test_cpu_clock_reads_the_cpu_seconds_the_block_spent() -> None:
    with cpu_clock() as clock:
        sum(range(2_000_000))
    assert 0 < clock.seconds < 60


def test_cpu_clock_does_not_count_sleeping() -> None:
    with cpu_clock() as clock:
        time.sleep(0.3)
    assert clock.seconds < 0.15
