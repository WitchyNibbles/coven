"""A parent killed by TERM or HUP takes the group of its reaped child with it.

Every runner starts its child in a new session, so a signal sent to the parent's own group (a
`timeout 600 python3 check.py`, a closed terminal, a CI cancel) no longer reaches the child. While
a runner waits it therefore handles TERM and HUP itself: it kills the group, then does what the
parent would have done (die by the signal, call the handler that was there, or ignore it). The
parent here is `parent_signal_probe.py`, run through `reaping.run_reaped`, so the session sweep
catches a child that a failing case leaves. A SIGKILL of the parent cannot be handled (see
docs/known-gaps.md).
"""

import signal
import sys
from pathlib import Path

import pytest
import reaping

from coven import proc

PROBE = Path(__file__).resolve().parent / "parent_signal_probe.py"
RUNNERS = ["coven.proc", "hook_support", "check_stages", "start_group"]
TERMINATING = [("term", signal.SIGTERM), ("hup", signal.SIGHUP)]


def run_parent(runner: str, mode: str, folder: Path) -> tuple[int | None, str]:
    """The probe's exit status (negative for a signal) and stdout."""
    done = reaping.run_reaped(
        [sys.executable, "-I", str(PROBE), runner, mode, str(folder)], timeout=20.0
    )
    return done.returncode, done.stdout


def pids(folder: Path, *names: str) -> list[int]:
    """The pids the command wrote down: its own and its member's, or the files named."""
    return [int(folder.joinpath(name).read_text()) for name in names or ("leader", "member")]


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize(("mode", "signum"), TERMINATING)
def test_a_parent_killed_by_the_signal_leaves_no_child_and_dies_by_it(
    runner: str, mode: str, signum: signal.Signals, tmp_path: Path
) -> None:
    status, out = run_parent(runner, mode, tmp_path)
    assert status == -signum
    assert out == ""
    assert all(reaping.wait_until_dead(pid) for pid in pids(tmp_path))


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize(("mode", "signum"), TERMINATING)
def test_a_handler_the_parent_had_is_called_after_the_group_is_killed(
    runner: str, mode: str, signum: signal.Signals, tmp_path: Path
) -> None:
    status, out = run_parent(runner, f"{mode}+handler", tmp_path)
    assert (status, out.startswith("survived")) == (0, True)
    assert (tmp_path / "handler").read_text() == f"{int(signum)}\n"
    assert all(reaping.wait_until_dead(pid) for pid in pids(tmp_path))


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize("mode", ["term", "hup"])
def test_a_parent_that_ignored_the_signal_carries_on_and_its_child_is_left_alone(
    runner: str, mode: str, tmp_path: Path
) -> None:
    status, out = run_parent(runner, f"{mode}+ignore", tmp_path)
    assert status == 0
    assert "finished" in out
    assert "survived" in out
    assert reaping.wait_until_dead(pids(tmp_path, "leader")[0])


@pytest.mark.parametrize("runner", RUNNERS)
def test_an_interrupt_still_ends_the_group_and_reaches_the_parent(
    runner: str, tmp_path: Path
) -> None:
    status, out = run_parent(runner, "int", tmp_path)
    assert (status, out) == (0, "interrupted\n")
    assert all(reaping.wait_until_dead(pid) for pid in pids(tmp_path))


def test_the_handlers_are_the_parents_again_when_the_runner_is_done() -> None:
    before = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)
    done = proc.run_reaped(["true"], timeout=5.0)
    assert done.returncode == 0
    assert (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)) == before
