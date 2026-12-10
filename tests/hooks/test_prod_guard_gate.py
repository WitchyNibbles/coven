"""prod_guard_gate.py: the entry hooks.json runs for the production guard. With the guard off it
exits 0 without reading stdin and without importing prod_guard; in every other case it hands over
to prod_guard, which decides exactly as it does when run directly."""

import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from support import load_module

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
GATE = HOOKS / "prod_guard_gate.py"
GUARD = HOOKS / "prod_guard.py"
ROLE = "COVEN_SESSION_ROLE"
PROD_COMMAND = "psql -h orders-db.example.internal -c 'x'"
STORE_GUARD = {
    "targets": [
        {"system": "orders-db", "kind": "production", "match": ["psql\\s+.*-h\\s*orders-db"]}
    ]
}
# What the gate must not import while the guard is off.
HEAVY = ("prod_guard", "subprocess", "logging", "pathlib", "typing", "ipaddress", "hook_support")

Run = Callable[..., subprocess.CompletedProcess[str]]


def home() -> Path:
    return Path(os.environ["HOME"])


def write_config(text: str) -> None:
    file = home() / ".config" / "coven" / "config.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


def store_without_guard_file() -> Path:
    store = home() / "coven-memory"
    (store / "systems").mkdir(parents=True)
    write_config(json.dumps({"memory_path": str(store)}))
    return store


def committed_store() -> Path:
    store = home() / "coven-memory"
    (store / "systems").mkdir(parents=True)
    (store / "approvals").mkdir()
    (store / "systems" / "guard.json").write_text(json.dumps(STORE_GUARD))
    for command in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "guard"]):
        subprocess.run(["git", "-C", str(store), *command], check=True, capture_output=True)
    return store


def bash(command: str) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/tmp"}


def read(path: str = "/tmp/x") -> dict[str, object]:
    return {"tool_name": "Read", "tool_input": {"file_path": path}}


def gate_run(payload: str) -> dict[str, Any]:
    """Run the gate in a fresh interpreter: its exit code, the modules it imported, and what is
    left on stdin."""
    code = (
        "import json, runpy, sys\n"
        "before = set(sys.modules)\n"
        "code = 0\n"
        "try:\n"
        f"    runpy.run_path({str(GATE)!r}, run_name='__main__')\n"
        "except SystemExit as stop:\n"
        "    code = stop.code\n"
        "new = sorted(set(sys.modules) - before)\n"
        "print(json.dumps({'code': code, 'new': new, 'stdin': sys.stdin.read()}))\n"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code],
        input=payload,
        capture_output=True,
        text=True,
        check=True,
    )
    result: dict[str, Any] = json.loads(done.stdout.splitlines()[-1])
    return result


def assert_never_loaded_the_guard(result: dict[str, Any]) -> None:
    loaded = set(result["new"])
    assert not loaded & set(HEAVY), sorted(loaded & set(HEAVY))


def test_with_no_config_and_no_store_the_gate_exits_0_before_it_imports_the_guard() -> None:
    result = gate_run("not even json")
    assert result["code"] == 0
    assert result["stdin"] == "not even json"
    assert_never_loaded_the_guard(result)


def test_with_a_store_that_has_no_guard_file_the_gate_exits_0_before_it_imports_the_guard() -> None:
    store_without_guard_file()
    result = gate_run(json.dumps(bash(PROD_COMMAND)))
    assert result["code"] == 0
    assert result["stdin"] == json.dumps(bash(PROD_COMMAND))
    assert_never_loaded_the_guard(result)


def verdicts(run_hook: Run, payload: object, env: dict[str, str]) -> tuple[tuple[object, ...], ...]:
    """(code, stdout, stderr) of the gate and of prod_guard.py itself, side by side."""
    both = []
    for script in (GATE, GUARD):
        done = run_hook(script, payload, env)
        both.append((done.returncode, done.stdout, done.stderr))
    return tuple(both)


def same_verdict(run_hook: Run, payload: object, env: dict[str, str]) -> tuple[object, ...]:
    gate, guard = verdicts(run_hook, payload, env)
    assert gate == guard
    return gate


def test_a_working_tree_guard_file_gives_the_same_verdicts_as_the_guard(run_hook: Run) -> None:
    committed_store()
    allowed = same_verdict(run_hook, read(), {})
    refused = same_verdict(run_hook, bash(PROD_COMMAND), {})
    assert allowed == (0, "", "")
    assert refused[0] == 2
    assert "'orders-db' is production" in str(refused[2])


def test_the_latch_alone_turns_the_gate_over_to_the_guard(run_hook: Run, tmp_path: Path) -> None:
    write_config(json.dumps({"memory_path": str(tmp_path / "nowhere"), "guard": "required"}))
    refused = same_verdict(run_hook, bash("ls"), {})
    assert refused[0] == 2
    assert "does not exist" in str(refused[2])
    assert same_verdict(run_hook, read(), {}) == (0, "", "")


@pytest.mark.parametrize("config", ["{nope", "[]", '{"guard": "maybe"}', '{"memory_path": "x"}'])
def test_a_broken_config_gives_the_same_verdicts_as_the_guard(run_hook: Run, config: str) -> None:
    write_config(config)
    unset = same_verdict(run_hook, bash("ls"), {})
    pm = same_verdict(run_hook, bash("ls"), {ROLE: "pm"})
    assert unset[0] == 0
    assert pm[0] == 2
    assert "run coven doctor" in str(pm[2])
    assert same_verdict(run_hook, read(), {ROLE: "pm"})[0] == 0


def test_a_store_without_a_guard_file_gives_the_same_verdicts_as_the_guard(run_hook: Run) -> None:
    store_without_guard_file()
    assert same_verdict(run_hook, bash(PROD_COMMAND), {ROLE: "pm"}) == (0, "", "")


def test_the_guard_is_still_runnable_directly(run_hook: Run) -> None:
    committed_store()
    assert run_hook(GUARD, bash(PROD_COMMAND), {}).returncode == 2
    assert run_hook(GUARD, read(), {}).returncode == 0


def load_gate() -> ModuleType:
    return load_module(GATE, "coven_test_gate")


class FakeGuard:
    """Stands in for prod_guard: what the gate returns is whatever its cli() returns."""

    @staticmethod
    def cli() -> int:
        return 7


@pytest.mark.parametrize("error", [RuntimeError("home"), OSError("disk"), ImportError("gone")])
def test_an_error_inside_the_gate_hands_over_to_the_guard(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    gate = load_gate()
    import guard_config  # on sys.path: loading the gate put the hooks folder there

    def broken() -> bool:
        raise error

    monkeypatch.setattr(guard_config, "guard_is_off", broken)
    monkeypatch.setitem(sys.modules, "prod_guard", FakeGuard)
    assert gate.main() == 7


def test_an_off_guard_never_looks_for_prod_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = load_gate()
    import guard_config

    monkeypatch.setattr(guard_config, "guard_is_off", lambda: True)
    monkeypatch.setitem(sys.modules, "prod_guard", None)  # importing it would raise
    assert gate.main() == 0


# --- a config read that hangs must not outlast the gate's own deadline ---

HOOKS_JSON = HOOKS / "hooks.json"
# A hook that Claude Code's own timer ends lets the call through. The gate's deadline and the
# guard's must end the run this far before that timer, which starts before the interpreter does
# and has to see the refusal written.
HOOK_TIMEOUT_MARGIN = 5.0


def read_hook_timeout() -> float:
    """The timeout hooks.json gives the gate's hook: what Claude Code waits before it gives up."""
    entries = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    timeouts = [
        hook["timeout"]
        for entry in entries
        for hook in entry["hooks"]
        if GATE.name in hook["command"]
    ]
    assert len(timeouts) == 1, "hooks.json runs the gate once"
    return float(timeouts[0])


HOOK_TIMEOUT = read_hook_timeout()


def test_the_gate_deadline_and_the_guard_deadline_end_a_run_before_the_hook_timeout() -> None:
    gate, guard = load_gate(), load_module(GUARD, "coven_test_gate_guard")
    assert gate.GATE_DEADLINE + guard.DEADLINE <= HOOK_TIMEOUT - HOOK_TIMEOUT_MARGIN


def make_config_a_fifo() -> None:
    """A config file nobody writes to: opening it for reading blocks for ever."""
    file = home() / ".config" / "coven" / "config.json"
    file.parent.mkdir(parents=True)
    os.mkfifo(file)


@pytest.mark.parametrize("role", [None, "pm"], ids=["unrestricted", "restricted"])
def test_a_config_read_that_hangs_ends_in_a_refusal_before_the_hook_timeout(
    role: str | None,
) -> None:
    make_config_a_fifo()
    env = {**os.environ, **({} if role is None else {ROLE: role})}
    # Wall-clock, bounded by the requirement: the refusal must come before Claude Code's own hook
    # timeout, or the call goes through. The right run waits out two timers, GATE_DEADLINE (2 s)
    # and then the guard's DEADLINE (20 s), 22 s plus the interpreter's start; the shortest wait a
    # broken run sits through is HOOK_TIMEOUT itself (a guard deadline of 29 s ends at 31 s), 8 s
    # over the right one, and a gate with no deadline waits for ever. CPU time cannot tell: both
    # wait asleep. The test above holds the margin of the two deadlines under the timeout, which no
    # load can move.
    started = time.monotonic()
    done = subprocess.run(
        [sys.executable, "-I", str(GATE)],
        input=json.dumps(bash("ls")),
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=HOOK_TIMEOUT + 10,
    )
    assert done.returncode == 2, done.stderr
    assert "took too long" in done.stderr
    assert time.monotonic() - started < HOOK_TIMEOUT


@pytest.fixture
def alarm_state() -> Iterator[object]:
    """What the test found: SIGALRM's handler and timer, put back afterwards."""
    handler = signal.getsignal(signal.SIGALRM)
    yield handler
    signal.setitimer(signal.ITIMER_REAL, 0)
    signal.signal(signal.SIGALRM, handler)


def test_the_off_path_leaves_no_timer_and_the_old_handler(
    monkeypatch: pytest.MonkeyPatch, alarm_state: object
) -> None:
    gate = load_gate()
    import guard_config

    monkeypatch.setattr(guard_config, "guard_is_off", lambda: True)
    assert gate.main() == 0
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)
    assert signal.getsignal(signal.SIGALRM) is alarm_state


def test_the_guard_starts_with_no_timer_and_the_old_handler(
    monkeypatch: pytest.MonkeyPatch, alarm_state: object
) -> None:
    gate = load_gate()
    import guard_config

    seen: list[object] = []

    class Guard:
        @staticmethod
        def cli() -> int:
            seen.extend([signal.getitimer(signal.ITIMER_REAL), signal.getsignal(signal.SIGALRM)])
            return 7

    monkeypatch.setattr(guard_config, "guard_is_off", lambda: False)
    monkeypatch.setitem(sys.modules, "prod_guard", Guard)
    assert gate.main() == 7
    assert seen == [(0.0, 0.0), alarm_state]


# How long the check that hangs, in the test below, sleeps.
HANG_SECONDS = 30


def test_a_check_past_the_gate_deadline_hands_over_with_the_timer_cleared(
    monkeypatch: pytest.MonkeyPatch, alarm_state: object
) -> None:
    gate = load_gate()
    import guard_config

    seen: list[object] = []

    class Guard:
        @staticmethod
        def cli() -> int:
            seen.extend([signal.getitimer(signal.ITIMER_REAL), signal.getsignal(signal.SIGALRM)])
            return 7

    def hangs() -> bool:
        time.sleep(HANG_SECONDS)
        return True

    monkeypatch.setattr(gate, "GATE_DEADLINE", 0.05)
    monkeypatch.setattr(guard_config, "guard_is_off", hangs)
    monkeypatch.setitem(sys.modules, "prod_guard", Guard)
    # Wall-clock, bounded by the hang this test sets up: the check sleeps HANG_SECONDS, so a gate
    # whose deadline does not cut it short waits that long, and one whose deadline is long enough
    # to be no use (past half of it) at least half. The right gate hands over after 0.05 s. CPU
    # time cannot tell: both wait asleep. The time is read before the exit code because a gate
    # that never cuts the sleep short returns 0 after it, and the code line would fail first.
    started = time.monotonic()
    code = gate.main()
    elapsed = time.monotonic() - started
    assert elapsed < HANG_SECONDS / 2
    assert code == 7
    assert seen == [(0.0, 0.0), alarm_state]
