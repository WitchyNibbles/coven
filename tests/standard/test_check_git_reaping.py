"""The check's own `git` calls end with the call, and a bad stage timeout is refused.

`check_repo.git` and `check-attr` feed every stage, so they follow the same rule as the tools:
stdin from /dev/null (or the names written), their own session, a timeout, the group killed.
`COVEN_CHECK_STAGE_TIMEOUT` is refused with a setup error when it is not a positive finite number.
"""

import os
import stat
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from support import receipt

# A `git` that records how it was started, leaves a `sleep 30`, and answers the questions the
# check asks of it. `hang` makes every call hang.
FAKE_GIT = """#!/bin/sh
sleep 30 &
echo $! > "$FAKE_GIT_MEMBER"
readlink /proc/self/fd/0 > "$FAKE_GIT_STDIN"
case "$1" in
  rev-parse) echo ok ;;
  -c) cat > "$FAKE_GIT_INPUT" ;;
esac
if [ -n "$FAKE_GIT_EXIT" ]; then echo "$FAKE_GIT_SAYS" >&2; exit "$FAKE_GIT_EXIT"; fi
if [ "$FAKE_GIT_HANG" = all ] || [ "$FAKE_GIT_HANG" = "$1" ]; then wait; fi
"""


def alive(pid: int) -> bool:
    """Whether `pid` still runs. A zombie is dead: the test session reaps the ones it adopted."""
    try:
        state = Path(f"/proc/{pid}/stat").read_bytes().rpartition(b")")[2].split()[0]
    except (OSError, IndexError):
        return False
    return state not in {b"Z", b"X"}


def wait_until_dead(pid: int, seconds: float = 2.0) -> bool:
    deadline = time.monotonic() + seconds
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.01)
    return not alive(pid)


@pytest.fixture
def fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A first `git` on PATH (see FAKE_GIT); its member is killed at the end whatever happens."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "git"
    script.write_text(FAKE_GIT)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    for name in ("MEMBER", "STDIN", "INPUT"):
        monkeypatch.setenv(f"FAKE_GIT_{name}", str(tmp_path / name.lower()))
    yield tmp_path
    member = tmp_path / "member"
    if member.exists():
        try:
            os.kill(int(member.read_text()), 9)
        except (ProcessLookupError, ValueError):
            pass


def test_git_reads_dev_null_and_leaves_no_member(check_repo: ModuleType, fake_git: Path):
    done = check_repo.git(fake_git, "rev-parse", "--show-toplevel")
    assert done.stdout == "ok\n"
    assert (fake_git / "stdin").read_text().strip() == "/dev/null"
    assert wait_until_dead(int((fake_git / "member").read_text()))


def test_git_that_hangs_is_stopped_with_an_error_naming_it(
    check_repo: ModuleType, fake_git: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("FAKE_GIT_HANG", "all")
    monkeypatch.setenv("COVEN_CHECK_GIT_TIMEOUT", "1")
    began = time.monotonic()
    with pytest.raises(check_repo.GitStopped) as stopped:
        check_repo.git(fake_git, "status", "--porcelain")
    assert str(stopped.value) == "git status: stopped after 1 s (COVEN_CHECK_GIT_TIMEOUT)"
    assert time.monotonic() - began < 1.0 + 2.0
    assert wait_until_dead(int((fake_git / "member").read_text()))


@pytest.mark.parametrize("says", ["", "fatal: it really exited 124"])
def test_a_git_that_exits_124_on_its_own_is_not_taken_for_a_timeout(
    check_repo: ModuleType, fake_git: Path, monkeypatch: pytest.MonkeyPatch, says: str
):
    monkeypatch.setenv("FAKE_GIT_EXIT", "124")
    monkeypatch.setenv("FAKE_GIT_SAYS", says)
    done = check_repo.git(fake_git, "status", "--porcelain")
    assert done.returncode == 124
    assert done.stderr.strip() == says


def test_check_attr_gets_the_names_on_stdin_and_leaves_no_member(
    check_repo: ModuleType, fake_git: Path
):
    (fake_git / "a.py").write_text("")
    check_repo.excluded_files(fake_git, [fake_git / "a.py"])
    assert (fake_git / "input").read_text() == "a.py\0"
    assert wait_until_dead(int((fake_git / "member").read_text()))


def test_a_hung_check_attr_is_stopped(
    check_repo: ModuleType, fake_git: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("FAKE_GIT_HANG", "-c")
    monkeypatch.setenv("COVEN_CHECK_GIT_TIMEOUT", "1")
    (fake_git / "a.py").write_text("")
    with pytest.raises(check_repo.GitStopped) as stopped:
        check_repo.excluded_files(fake_git, [fake_git / "a.py"])
    assert str(stopped.value) == "git check-attr: stopped after 1 s (COVEN_CHECK_GIT_TIMEOUT)"
    assert wait_until_dead(int((fake_git / "member").read_text()))


@pytest.mark.parametrize("mode", ["fast", "install"])
def test_a_stopped_git_ends_the_check_with_a_setup_error_not_a_traceback(
    check: ModuleType,
    fake_git: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
):
    monkeypatch.setenv("FAKE_GIT_HANG", "all")
    monkeypatch.setenv("COVEN_CHECK_GIT_TIMEOUT", "1")
    monkeypatch.chdir(fake_git)
    assert check.main([mode]) == 2
    last = capsys.readouterr().out.splitlines()[-1]
    if mode == "install":
        assert last == 'install: error="git rev-parse: stopped after 1 s (COVEN_CHECK_GIT_TIMEOUT)"'
    else:
        assert (
            last
            == 'CHECK fast exit=2 sha=none dirty=no error="git rev-parse: stopped after 1 s (COVEN_CHECK_GIT_TIMEOUT)"'
        )


BAD_TIMEOUTS = ["abc", "-5", "0", "nan", "30m", "inf", "1e999", " ", "-inf", "0.0"]


@pytest.mark.parametrize("value", BAD_TIMEOUTS)
def test_a_bad_stage_timeout_is_refused_with_a_setup_error(run_check, py_project: Path, value: str):
    out = run_check(py_project, "fast", env={"COVEN_CHECK_STAGE_TIMEOUT": value})
    assert out.returncode == 2
    assert "Traceback" not in out.stderr
    assert receipt(out) == (
        f'CHECK fast exit=2 sha=none dirty=no error="COVEN_CHECK_STAGE_TIMEOUT={value} '
        'is not a positive number of seconds"'
    )


@pytest.mark.parametrize("value", BAD_TIMEOUTS)
def test_a_bad_stage_timeout_is_refused_in_install_mode_too(
    run_check, py_project: Path, value: str
):
    out = run_check(py_project, "install", env={"COVEN_CHECK_STAGE_TIMEOUT": value})
    assert out.returncode == 2
    assert out.stdout.splitlines()[-1] == (
        f'install: error="COVEN_CHECK_STAGE_TIMEOUT={value} is not a positive number of seconds"'
    )


@pytest.mark.parametrize(
    ("value", "seconds"), [("90", 90.0), ("0.5", 0.5), (" 7 ", 7.0), ("1e3", 1000.0)]
)
def test_a_good_stage_timeout_is_used(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch, value: str, seconds: float
):
    monkeypatch.setenv("COVEN_CHECK_STAGE_TIMEOUT", value)
    assert check_stages.timeout_problem() is None
    assert check_stages.stage_timeout() == seconds


@pytest.mark.parametrize("value", [None, ""])
def test_an_unset_or_empty_stage_timeout_is_an_hour(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch, value: str | None
):
    if value is None:
        monkeypatch.delenv("COVEN_CHECK_STAGE_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("COVEN_CHECK_STAGE_TIMEOUT", value)
    assert check_stages.timeout_problem() is None
    assert check_stages.stage_timeout() == 3600.0


@pytest.mark.parametrize("value", BAD_TIMEOUTS)
def test_a_tool_run_with_a_bad_stage_timeout_fails_loudly_not_silently(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, value: str
):
    monkeypatch.setenv("COVEN_CHECK_STAGE_TIMEOUT", value)
    with pytest.raises(ValueError, match="is not a positive number of seconds"):
        check_stages.run_group(["true"], cwd=tmp_path, stage="lint")


@pytest.mark.parametrize("value", BAD_TIMEOUTS)
def test_a_bad_git_timeout_is_refused_with_a_setup_error(run_check, py_project: Path, value: str):
    out = run_check(py_project, "fast", env={"COVEN_CHECK_GIT_TIMEOUT": value})
    assert out.returncode == 2
    assert "Traceback" not in out.stderr
    assert receipt(out) == (
        f'CHECK fast exit=2 sha=none dirty=no error="COVEN_CHECK_GIT_TIMEOUT={value} '
        'is not a positive number of seconds"'
    )


@pytest.mark.parametrize("value", BAD_TIMEOUTS)
def test_a_bad_git_timeout_is_refused_in_install_mode_too(run_check, py_project: Path, value: str):
    out = run_check(py_project, "install", env={"COVEN_CHECK_GIT_TIMEOUT": value})
    assert out.returncode == 2
    assert out.stdout.splitlines()[-1] == (
        f'install: error="COVEN_CHECK_GIT_TIMEOUT={value} is not a positive number of seconds"'
    )


@pytest.mark.parametrize(
    ("value", "seconds"), [("90", 90.0), ("0.5", 0.5), (" 7 ", 7.0), ("1e3", 1000.0)]
)
def test_a_good_git_timeout_is_used(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch, value: str, seconds: float
):
    monkeypatch.setenv("COVEN_CHECK_GIT_TIMEOUT", value)
    assert check_stages.timeout_problem() is None
    assert check_stages.git_timeout() == seconds


@pytest.mark.parametrize("value", [None, ""])
def test_an_unset_or_empty_git_timeout_is_two_minutes(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch, value: str | None
):
    if value is None:
        monkeypatch.delenv("COVEN_CHECK_GIT_TIMEOUT", raising=False)
    else:
        monkeypatch.setenv("COVEN_CHECK_GIT_TIMEOUT", value)
    assert check_stages.timeout_problem() is None
    assert check_stages.git_timeout() == 120.0


def test_the_two_timeouts_do_not_change_each_other(
    check_stages: ModuleType, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("COVEN_CHECK_GIT_TIMEOUT", "5")
    monkeypatch.delenv("COVEN_CHECK_STAGE_TIMEOUT", raising=False)
    assert check_stages.stage_timeout() == 3600.0
    monkeypatch.setenv("COVEN_CHECK_STAGE_TIMEOUT", "9")
    monkeypatch.delenv("COVEN_CHECK_GIT_TIMEOUT")
    assert check_stages.git_timeout() == 120.0
