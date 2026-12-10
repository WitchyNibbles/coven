"""coven.proc: every process the CLI starts ends with the call, whatever it started in turn.

`run_reaped` is the one runner for the CLI. The hooks cannot import `coven`, so they have their own
copy in `hooks/hook_support.py`; both must pass the same cases, so the cases below take the runner
as a parameter and `RUNNERS` holds both.

A member that escaped the group with `setsid` is not tested here: the CLI is not a child subreaper
(it must not adopt the user's orphans), so it cannot reach one. `tests/test_reaping.py` covers that
with the test-side reaper.
"""

import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from reaping import wait_until_dead
from support import load_module

from coven import claude_version, proc, project
from coven.memory import store
from coven.opencode import checks_isolation, install, runtime
from coven.pm import rows

HOOKS = Path(__file__).resolve().parents[1] / "hooks"
hook_support = load_module(HOOKS / "hook_support.py", "coven_hook_support_proc")

RUNNERS = [
    pytest.param(proc.run_reaped, id="coven.proc"),
    pytest.param(hook_support.run_reaped, id="hook_support"),
]
# How long each runner's own wait for a killed leader may take.
REAP_SECONDS = {
    proc.run_reaped: proc.REAP_SECONDS,
    hook_support.run_reaped: hook_support.REAP_SECONDS,
}
GRACE = 0.3

type Runner = Callable[..., subprocess.CompletedProcess[Any]]


def first_pid(text: str) -> int:
    return int(text.splitlines()[0])


@pytest.fixture
def started() -> Any:
    """The pids a test started, killed at the end so a failing test leaves no `sleep 30`."""
    pids: list[int] = []
    yield pids
    for pid in pids:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


@pytest.mark.parametrize("run", RUNNERS)
def test_it_returns_the_exit_code_and_both_streams(run: Runner) -> None:
    done = run(["sh", "-c", "echo out; echo err >&2; exit 3"], timeout=5.0)
    assert (done.returncode, done.stdout, done.stderr) == (3, "out\n", "err\n")
    assert done.args == ["sh", "-c", "echo out; echo err >&2; exit 3"]


@pytest.mark.parametrize("run", RUNNERS)
def test_a_line_that_reads_stdin_gets_dev_null(run: Runner) -> None:
    done = run(["sh", "-c", "readlink /proc/self/fd/0; cat; echo done"], timeout=5.0)
    assert done.stdout == "/dev/null\ndone\n"


@pytest.mark.parametrize("run", RUNNERS)
def test_it_writes_the_input_it_is_given(run: Runner) -> None:
    assert run(["cat"], timeout=5.0, input="hello\n").stdout == "hello\n"


@pytest.mark.parametrize("run", RUNNERS)
def test_it_runs_the_process_as_leader_of_its_own_session(run: Runner) -> None:
    code = "import os; print(os.getpid() == os.getpgrp() == os.getsid(0))"
    assert run([sys.executable, "-I", "-c", code], timeout=5.0).stdout == "True\n"


@pytest.mark.parametrize("run", RUNNERS)
def test_it_passes_the_folder_and_the_environment(run: Runner, tmp_path: Path) -> None:
    done = run(["sh", "-c", "pwd; echo $PROBE"], timeout=5.0, cwd=tmp_path, env={"PROBE": "kept"})
    assert done.stdout == f"{tmp_path.resolve()}\nkept\n"


@pytest.mark.parametrize("run", RUNNERS)
def test_a_background_member_that_holds_the_output_does_not_stall_the_read(
    run: Runner, started: list[int]
) -> None:
    # Wall-clock, bounded by the hangs this test sets up: a read that waits for the member stalls
    # until the run's own timeout, or the member's 30 s sleep if the timeout does not fire, so
    # either takes at least `timeout`. CPU time cannot tell: both wait asleep.
    timeout = 10.0
    began = time.monotonic()
    done = run(["sh", "-c", "sleep 30 & echo hi"], timeout=timeout)
    assert time.monotonic() - began < timeout
    assert done.stdout == "hi\n"


@pytest.mark.parametrize("run", RUNNERS)
def test_a_member_that_outlives_its_leader_is_killed(run: Runner, started: list[int]) -> None:
    done = run(["sh", "-c", "sleep 30 & echo $!"], timeout=10.0)
    member = first_pid(done.stdout)
    started.append(member)
    assert wait_until_dead(member)


@pytest.mark.parametrize("run", RUNNERS)
def test_a_timeout_raises_after_it_killed_the_group(run: Runner, started: list[int]) -> None:
    # Wall-clock, bounded by the hangs this test sets up: a call that waits for the member takes
    # its 30 s sleep, and one whose group kill fails waits out the runner's REAP_SECONDS for the
    # leader, so either takes at least timeout + REAP_SECONDS. CPU time cannot tell: both wait
    # asleep.
    timeout = 1.0
    began = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired) as raised:
        run(["sh", "-c", "sleep 30 & echo $!; wait"], timeout=timeout)
    assert time.monotonic() - began < timeout + REAP_SECONDS[run]
    member = first_pid(raised.value.output)
    started.append(member)
    assert wait_until_dead(member)


@pytest.mark.parametrize("run", RUNNERS)
def test_an_interrupt_while_waiting_kills_the_group_then_propagates(
    run: Runner, monkeypatch: pytest.MonkeyPatch, started: list[int]
) -> None:
    original = subprocess.Popen.wait
    seen: list[int] = []

    def interrupted(self: subprocess.Popen[Any], timeout: float | None = None) -> int:
        if not seen:
            seen.append(self.pid)
            raise KeyboardInterrupt
        return original(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run(["sh", "-c", "sleep 30 & echo $!; wait"], timeout=5.0)
    monkeypatch.undo()
    started.append(seen[0])
    assert wait_until_dead(seen[0])


@pytest.mark.parametrize("run", RUNNERS)
def test_a_program_that_is_not_there_raises_and_leaves_nothing(run: Runner) -> None:
    with pytest.raises(FileNotFoundError):
        run(["coven-no-such-program"], timeout=5.0)


@pytest.mark.parametrize("run", RUNNERS)
def test_a_byte_that_is_not_utf8_reads_as_a_replacement_character(run: Runner) -> None:
    done = run(["sh", "-c", r"printf 'a\377b'"], timeout=5.0)
    assert done.stdout == "a�b"


def test_start_group_gives_a_process_its_own_session_and_dev_null() -> None:
    code = "import os; print(os.getpid() == os.getpgrp() == os.getsid(0), os.readlink('/proc/self/fd/0'))"
    process = proc.start_group(
        [sys.executable, "-I", "-c", code], stdout=subprocess.PIPE, text=True
    )
    out, _ = process.communicate(timeout=5.0)
    assert out == "True /dev/null\n"


class Server:
    """A server stand-in: a shell that prints the pid of the member it started."""

    def __init__(self, script: str) -> None:
        self.process = proc.start_group(["sh", "-c", script], stdout=subprocess.PIPE, text=True)
        assert self.process.stdout is not None
        self.member = first_pid(self.process.stdout.readline())

    def close(self) -> None:
        if self.process.stdout:
            self.process.stdout.close()


@pytest.fixture
def server_script() -> Any:
    servers: list[Server] = []

    def make(script: str) -> Server:
        servers.append(Server(script))
        return servers[-1]

    yield make
    for server in servers:
        for pid in (server.process.pid, server.member):
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        server.process.wait(timeout=5.0)
        server.close()


def test_stop_group_ends_a_leader_that_ignores_term_and_its_child(
    server_script: Callable[[str], Server],
) -> None:
    server = server_script('trap "" TERM; sleep 30 & echo $!; while :; do sleep 1; done')
    # Wall-clock, bounded by the hang this test sets up: the leader ignores TERM, so a stop that
    # does not KILL the group after the grace waits out proc.REAP_SECONDS for it, and takes at
    # least GRACE + REAP_SECONDS. CPU time cannot tell: it waits asleep.
    began = time.monotonic()
    code = proc.stop_group(server.process, GRACE)
    assert time.monotonic() - began < GRACE + proc.REAP_SECONDS
    assert code == -9
    assert wait_until_dead(server.member)


def test_stop_group_kills_a_member_that_ignores_term_after_the_leader_left(
    server_script: Callable[[str], Server],
) -> None:
    server = server_script(
        # the member says its pid only once it ignores TERM, so the test cannot race the trap
        '(trap "" TERM; exec sh -c "echo \\$\\$; exec sleep 30") & wait'
    )
    code = proc.stop_group(server.process, GRACE)
    assert code == -15  # the leader obeyed TERM; the member did not, and still died
    assert wait_until_dead(server.member)


def test_stop_group_returns_at_once_for_a_server_that_stops_on_term(
    server_script: Callable[[str], Server],
) -> None:
    server = server_script("sleep 30 & echo $!; wait")
    # Wall-clock, bounded by the hang this test sets up: the server stops on TERM, so a stop that
    # sleeps out the grace instead of waiting on the leader takes at least `grace`. CPU time
    # cannot tell: it waits asleep.
    grace = 5.0
    began = time.monotonic()
    proc.stop_group(server.process, grace)
    assert time.monotonic() - began < grace
    assert wait_until_dead(server.member)


def test_stop_group_kills_the_group_when_the_wait_is_interrupted(
    server_script: Callable[[str], Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    server = server_script('trap "" TERM; sleep 30 & echo $!; while :; do sleep 1; done')
    original = subprocess.Popen.wait
    calls: list[float | None] = []

    def interrupted(self: subprocess.Popen[Any], timeout: float | None = None) -> int:
        calls.append(timeout)
        if len(calls) == 1:
            raise KeyboardInterrupt
        return original(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        proc.stop_group(server.process, 5.0)
    monkeypatch.undo()
    assert wait_until_dead(server.member)
    assert server.process.poll() == -9


def test_stop_group_on_a_server_that_already_ended_returns_its_code(
    server_script: Callable[[str], Server],
) -> None:
    # the member ignores TERM, so only the final KILL can end it, and the leader is long gone
    server = server_script('(trap "" TERM; exec sh -c "echo \\$\\$; exec sleep 30") & exit 4')
    assert server.process.wait(timeout=5.0) == 4
    assert proc.stop_group(server.process, GRACE) == 4
    assert wait_until_dead(server.member)


# ---- the sites: each place the CLI starts a process goes through coven.proc ----------------------


class Leaky:
    """A fake tool that records its stdin, starts a `sleep 30` member and prints `stdout`.

    The member's own output goes to /dev/null, so a runner that reads pipes does not wait for it:
    what the sites are tested for is that the member is gone when the call returns.
    """

    def __init__(self, folder: Path, name: str, stdout: str = "", exit_code: int = 0) -> None:
        self.record = folder / f"{name}.record"
        self.record.mkdir(parents=True)
        self.path = folder / name
        self.path.write_text(
            "#!/bin/sh\n"
            f"readlink /proc/self/fd/0 > {self.record}/stdin\n"
            f"sleep 30 >/dev/null 2>&1 &\n"
            f"echo $! > {self.record}/member\n"
            f"printf '%s' '{stdout}'\n"
            f"exit {exit_code}\n"
        )
        self.path.chmod(0o755)

    @property
    def member(self) -> int:
        return int((self.record / "member").read_text())

    @property
    def stdin(self) -> str:
        return (self.record / "stdin").read_text().strip()


@pytest.fixture
def tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Leaky]:
    """Make fake tools in a folder that leads PATH; every member they start is killed at the end."""
    folder = tmp_path / "tools"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    made: list[Leaky] = []

    def make(name: str, stdout: str = "", exit_code: int = 0) -> Leaky:
        made.append(Leaky(folder, name, stdout, exit_code))
        return made[-1]

    yield make
    for tool in made:
        try:
            os.kill(tool.member, 9)
        except (ProcessLookupError, FileNotFoundError):
            pass


@pytest.fixture
def open_stdin() -> Any:
    """This process's stdin is a pipe that stays open: what a tool would inherit from a terminal."""
    saved = os.dup(0)
    read, write = os.pipe()
    os.dup2(read, 0)
    yield
    os.dup2(saved, 0)
    for fd in (saved, read, write):
        os.close(fd)


def tool_env() -> dict[str, str]:
    return {"PATH": os.environ["PATH"]}


def call_claude_version(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("claude", "2.1.325 (Claude Code)\n")
    claude_version.installed()
    return tool


def call_pm_rows(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("claude", "[]")
    rows.load_rows()
    return tool


def call_project_toplevel(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("git", str(tmp_path))
    project._toplevel(tmp_path)
    return tool


def call_memory_git(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("git")
    store.git(tmp_path, "status")
    return tool


def call_memory_gh(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("gh", '{"visibility": "PRIVATE"}')
    assert store.remote_warning("owner/name") is None
    return tool


def call_opencode_probe(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("opencode", "opencode 2.3.2\n")
    runtime.probe(tool.path, ["--version"], tool_env())
    return tool


def call_npm_install(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("npm")
    install._run_npm(str(tool.path), tmp_path, "1.0.0", tool_env())
    return tool


def call_git_clone(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("git")
    install._run_git(str(tool.path), ["status"])
    return tool


def call_isolation_probe(tools: Callable[..., Leaky], tmp_path: Path) -> Leaky:
    tool = tools("wrapper")
    checks_isolation.probe_isolation(tool.path, tool_env())
    return tool


SITES = [
    pytest.param(call_claude_version, id="claude_version"),
    pytest.param(call_pm_rows, id="pm.rows"),
    pytest.param(call_project_toplevel, id="project"),
    pytest.param(call_memory_git, id="memory.store git"),
    pytest.param(call_memory_gh, id="memory.store gh"),
    pytest.param(call_opencode_probe, id="opencode.runtime"),
    pytest.param(call_npm_install, id="opencode.install npm"),
    pytest.param(call_git_clone, id="opencode.install git"),
    pytest.param(call_isolation_probe, id="opencode.checks_isolation"),
]


@pytest.mark.usefixtures("open_stdin")
@pytest.mark.parametrize("call", SITES)
def test_a_site_gives_the_tool_dev_null_and_kills_the_member_it_leaves(
    call: Callable[[Callable[..., Leaky], Path], Leaky],
    tools: Callable[..., Leaky],
    tmp_path: Path,
) -> None:
    tool = call(tools, tmp_path)
    assert tool.stdin == "/dev/null"
    assert wait_until_dead(tool.member)


def test_project_gives_up_on_a_git_that_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "tools"
    folder.mkdir()
    (folder / "git").write_text("#!/bin/sh\nsleep 30 & echo $! > member\nwait\n")
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(project, "GIT_TIMEOUT", 0.5)
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(project.ProjectError, match="git did not answer in 0.5 s"):
        project._toplevel(work)
    assert wait_until_dead(int((work / "member").read_text()))
