"""Deterministic probe contracts, without starting Codex or a provider."""

import contextlib
import http.client
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
import reaping
from support import REPO, load_module


@pytest.fixture(scope="module")
def probe() -> ModuleType:
    return load_module(REPO / "codex/probes/native_runtime.py", "native_probe_test", register=True)


@pytest.mark.parametrize(
    ("kind", "delta"),
    [
        ("message", "response.output_text.delta"),
        ("custom_tool_call", "response.custom_tool_call_input.delta"),
        ("function_call", "response.function_call_arguments.delta"),
    ],
)
def test_response_packets_complete_the_item(probe: ModuleType, kind: str, delta: str) -> None:
    items = {
        "message": probe.message("PROBE_OK", 1),
        "custom_tool_call": probe.custom_call("text('probe')", 1),
        "function_call": probe.function_call("wait_agent", {"timeout_ms": 1000}, 1),
    }
    item = items[kind]
    packets = probe.response_packets(item, 1)
    decoded = []
    for packet in packets.decode().strip().split("\n\n"):
        event, data = packet.split("\n")
        payload = json.loads(data.removeprefix("data: "))
        assert event == "event: " + payload["type"]
        decoded.append(payload)
    assert [entry["sequence_number"] for entry in decoded] == list(range(5))
    assert decoded[2]["type"] == delta
    assert decoded[-1]["response"]["output"] == [item]


def test_child_marker_must_be_in_agent_message(probe: ModuleType) -> None:
    assert not probe.is_child([{"role": "user", "content": "CHILD_ONLY"}])
    assert not probe.is_child([{"type": "agent_message", "content": "parent notice"}])
    assert probe.is_child([{"type": "agent_message", "content": "CHILD_ONLY"}])


def test_custom_role_must_appear_in_spawn_schema(probe: ModuleType) -> None:
    tools = [
        {
            "type": "additional_tools",
            "tools": [
                {
                    "tools": [
                        {"name": "spawn_agent", "parameters": {"enum": ["coven-reviewer"]}},
                    ]
                }
            ],
        }
    ]
    assert probe.reviewer_available(tools)
    assert not probe.reviewer_available([{"type": "message", "content": "coven-reviewer"}])


def test_tool_effect_checks_require_the_hook_and_file_result(
    probe: ModuleType, tmp_path: Path
) -> None:
    marker = tmp_path / "marker.txt"
    hooks = [
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "cwd": str(tmp_path),
            "tool_input": {"command": probe.SHELL_COMMAND},
        }
    ]
    marker.write_text(probe.PAYLOAD)
    probe.verify_effect(hooks, "Bash", marker, True)
    with pytest.raises(probe.ProbeError):
        probe.verify_effect(hooks, "Bash", marker, False)
    with pytest.raises(probe.ProbeError):
        probe.verify_effect([], "Bash", marker, True)
    with pytest.raises(probe.ProbeError):
        probe.verify_effect([dict(hooks[0], cwd="/wrong")], "Bash", marker, True)
    marker.unlink()
    probe.verify_effect(hooks, "Bash", marker, False)
    with pytest.raises(probe.ProbeError):
        probe.verify_effect(hooks, "Bash", marker, True)


def test_child_identity_must_match_parent_both_hooks_and_spawn(probe: ModuleType) -> None:
    events = [
        {"type": "thread.started", "thread_id": "parent"},
        {
            "type": "item.completed",
            "item": {
                "type": "collab_tool_call",
                "tool": "spawn_agent",
                "sender_thread_id": "parent",
                "receiver_thread_ids": ["child"],
                "status": "completed",
            },
        },
        {
            "type": "item.completed",
            "item": {
                "type": "collab_tool_call",
                "tool": "wait",
                "sender_thread_id": "parent",
                "receiver_thread_ids": [],
                "status": "completed",
            },
        },
    ]
    common = {"session_id": "parent", "agent_id": "child", "agent_type": "coven-reviewer"}
    hooks = [
        dict(common, hook_event_name="SubagentStart"),
        dict(common, hook_event_name="PreToolUse", tool_name="Bash"),
        dict(common, hook_event_name="SubagentStop"),
    ]
    probe.verify_child_identity(events, hooks)
    for index in range(len(hooks)):
        for field in ("session_id", "agent_id", "agent_type"):
            wrong = [dict(hook) for hook in hooks]
            wrong[index][field] = "other"
            with pytest.raises(probe.ProbeError):
                probe.verify_child_identity(events, wrong)
    with pytest.raises(probe.ProbeError):
        probe.verify_child_identity(events[:2], hooks)


def test_jsonl_output_must_be_one_object_per_line(probe: ModuleType) -> None:
    assert probe.parse_jsonl('{"type": "turn.started"}\n\n{"type": "x"}\n') == [
        {"type": "turn.started"},
        {"type": "x"},
    ]
    for text in ("Reading input\n", "[1]\n"):
        with pytest.raises(probe.ProbeError):
            probe.parse_jsonl(text)


def tool_output(*texts: str) -> list[dict[str, object]]:
    blocks = [{"type": "input_text", "text": text} for text in texts]
    return [{"type": "custom_tool_call_output", "output": blocks}]


def test_tool_result_tells_a_hook_block_from_a_completed_call(probe: ModuleType) -> None:
    blocked = tool_output(
        "Script failed\n", f"Command blocked by PreToolUse hook: {probe.DENY_REASON}"
    )
    completed = tool_output("Script completed\n")
    probe.verify_tool_result(blocked, False)
    probe.verify_tool_result(completed, True)
    for inputs, ran in ((blocked, True), (completed, False)):
        with pytest.raises(probe.ProbeError):
            probe.verify_tool_result(inputs, ran)


@pytest.mark.parametrize("ran", [True, False])
def test_tool_result_is_required(probe: ModuleType, ran: bool) -> None:
    with pytest.raises(probe.ProbeError):
        probe.verify_tool_result([], ran)


def test_a_failed_script_that_no_hook_blocked_is_not_a_denial(probe: ModuleType) -> None:
    with pytest.raises(probe.ProbeError):
        probe.verify_tool_result(tool_output("Script failed\n", "sandbox error"), False)


@pytest.mark.parametrize(
    ("tool", "item_type"), [("Bash", "command_execution"), ("apply_patch", "file_change")]
)
def test_native_event_exists_exactly_when_the_tool_ran(
    probe: ModuleType, tool: str, item_type: str
) -> None:
    started = {"type": "item.started", "item": {"type": item_type, "status": "in_progress"}}
    completed = {"type": "item.completed", "item": {"type": item_type, "status": "completed"}}
    probe.verify_native_event([started, completed], tool, True)
    probe.verify_native_event([], tool, False)
    for events, ran in (([], True), ([started], True), ([started], False), ([completed], False)):
        with pytest.raises(probe.ProbeError):
            probe.verify_native_event(events, tool, ran)


def test_child_result_needs_the_answer_and_a_completed_wait(probe: ModuleType) -> None:
    wait = [
        {"type": "function_call", "name": "wait_agent", "call_id": "call_2"},
        {"type": "function_call_output", "call_id": "call_2", "output": '{"timed_out":false}'},
    ]
    answer = {"type": "agent_message", "recipient": "/root", "content": probe.CHILD_RESULT}
    probe.verify_child_result([*wait, answer])
    timed_out = [wait[0], dict(wait[1], output='{"timed_out":true}'), answer]
    to_child = [*wait, dict(answer, recipient="/root/probe_review")]
    for inputs in (wait, [answer], timed_out, to_child):
        with pytest.raises(probe.ProbeError):
            probe.verify_child_result(inputs)


def test_role_instructions_must_reach_the_child_as_a_developer_message(
    probe: ModuleType,
) -> None:
    instructions = "\nYou review code.\nNever edit files.\n"
    message = {
        "type": "message",
        "role": "developer",
        "content": [{"type": "input_text", "text": f"Intro\n{instructions}"}],
    }
    probe.verify_role_instructions([message], instructions)
    for inputs in ([], [dict(message, role="user")]):
        with pytest.raises(probe.ProbeError):
            probe.verify_role_instructions(inputs, instructions)


def session_start(source: str, thread: str) -> dict[str, object]:
    return {"hook_event_name": "SessionStart", "source": source, "session_id": thread}


def test_resume_needs_the_same_thread_the_resume_hook_and_the_history(
    probe: ModuleType,
) -> None:
    started = [{"type": "thread.started", "thread_id": "one"}]
    other = [{"type": "thread.started", "thread_id": "two"}]
    hooks = [session_start("startup", "one"), session_start("resume", "one")]
    history = [{"type": "message", "role": "assistant", "content": probe.FIRST_REPLY}]
    probe.verify_resume(started, started, hooks, history)
    wrong = (
        (started, other, hooks, history),
        (started, started, hooks[:1], history),
        (started, started, [hooks[0], session_start("startup", "one")], history),
        (started, started, [hooks[0], session_start("resume", "two")], history),
        (started, started, hooks, [dict(history[0], role="user")]),
    )
    for first, second, seen, inputs in wrong:
        with pytest.raises(probe.ProbeError):
            probe.verify_resume(first, second, seen, inputs)


def test_processes_are_found_by_environment_command_line_or_directory(
    probe: ModuleType, tmp_path: Path
) -> None:
    root = tmp_path / "scratch"
    root.mkdir()
    proc = tmp_path / "proc"
    for pid, environ, cmdline, cwd in (
        (11, f"HOME={root}/home\0", "node\0", tmp_path),
        (12, "", f"python\0{root}/hook.py\0", tmp_path),
        (13, "", "sleep\0", root),
        (14, "HOME=/elsewhere\0", "sleep\0", tmp_path),
    ):
        entry = proc / str(pid)
        entry.mkdir(parents=True)
        (entry / "environ").write_text(environ)
        (entry / "cmdline").write_text(cmdline)
        (entry / "cwd").symlink_to(cwd)
    (proc / "self").mkdir()
    assert probe.processes_using(root, proc) == [11, 12, 13]


def test_codex_environment_holds_nothing_from_the_host(
    probe: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "host-secret")
    scratch = probe.Scratch(tmp_path)
    env = probe.scratch_environment(scratch, "http://127.0.0.1:1", "/usr/bin")
    assert "OPENAI_API_KEY" not in env
    assert env["HOME"] == str(tmp_path / "home")
    assert env["CODEX_HOME"] == str(tmp_path / "codex")
    assert env["TMPDIR"] == str(tmp_path / "tmp")
    assert env["PATH"] == "/usr/bin"
    assert env["HTTPS_PROXY"] == env["HTTP_PROXY"] == "http://127.0.0.1:1"
    assert env["NO_PROXY"] == "127.0.0.1"


def test_codex_config_uses_only_the_scripted_provider(probe: ModuleType) -> None:
    config = tomllib.loads(probe.config_toml("http://127.0.0.1:1"))
    provider = config["model_providers"][config["model_provider"]]
    assert provider["base_url"] == "http://127.0.0.1:1/v1"
    assert provider["requires_openai_auth"] is False
    assert provider["supports_websockets"] is False
    assert config["approval_policy"] == "never"
    assert config["sandbox_mode"] == "workspace-write"
    assert config["analytics"]["enabled"] is False
    assert config["check_for_update_on_startup"] is False
    assert not any(
        config["features"][name] for name in ("plugins", "remote_plugin", "daemon_auto_start")
    )


def test_tool_script_calls_once_then_finishes(probe: ModuleType) -> None:
    script = probe.tool_script("text('probe')")
    assert script([], 1)["type"] == "custom_tool_call"
    assert script([{"type": "custom_tool_call_output"}], 2)["type"] == "message"


def test_spawn_script_drives_parent_and_child_separately(probe: ModuleType) -> None:
    script = probe.spawn_script()
    spawned = [{"type": "function_call", "name": "spawn_agent"}]
    waited = [*spawned, {"type": "function_call", "name": "wait_agent"}]
    answer = {"type": "agent_message", "recipient": "/root", "content": probe.CHILD_RESULT}
    child = [*spawned, {"type": "agent_message", "content": "CHILD_ONLY"}]
    assert script([], 1)["name"] == "spawn_agent"
    assert script(spawned, 2)["name"] == "wait_agent"
    assert script(child, 3)["type"] == "custom_tool_call"
    finished = script([*child, {"type": "custom_tool_call_output"}], 4)
    assert finished["content"][0]["text"] == probe.CHILD_RESULT
    assert script([*waited, answer], 5)["content"][0]["text"] == "PARENT_OK"


def test_spawn_script_stops_waiting_for_a_silent_child(probe: ModuleType) -> None:
    wait = {"type": "function_call", "name": "wait_agent"}
    history = [{"type": "function_call", "name": "spawn_agent"}, wait, wait, wait]
    assert probe.spawn_script()(history, 1)["type"] == "message"


def run_scratch_hook(
    probe: ModuleType, root: Path, mode: str, tool: str
) -> subprocess.CompletedProcess[str]:
    """Run the PreToolUse command the probe writes into a scratch hooks.json."""
    scratch = probe.Scratch(root)
    scratch.root.mkdir()
    probe.prepare(scratch, "http://127.0.0.1:1", mode, roles=False)
    hooks = json.loads((scratch.codex_home / "hooks.json").read_text())
    command = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    event = {"hook_event_name": "PreToolUse", "tool_name": tool}
    return reaping.run_reaped(shlex.split(command), timeout=30.0, input=json.dumps(event))


@pytest.mark.parametrize(
    ("mode", "code", "stderr"),
    [("allow", 0, ""), ("stderr", 2, "DENIED_BY_PROBE\n"), ("silent", 2, ""), ("json", 0, "")],
)
def test_scratch_hook_answers_as_its_mode_says(
    probe: ModuleType, tmp_path: Path, mode: str, code: int, stderr: str
) -> None:
    done = run_scratch_hook(probe, tmp_path / "scratch", mode, "Bash")
    assert (done.returncode, done.stderr) == (code, stderr)
    decision = json.loads(done.stdout or "{}").get("hookSpecificOutput", {})
    assert decision.get("permissionDecision") == ("deny" if mode == "json" else None)
    logged = probe.Scratch(tmp_path / "scratch").hooks()
    assert logged == [{"hook_event_name": "PreToolUse", "tool_name": "Bash"}]


def test_scratch_hook_lets_the_spawn_tool_through(probe: ModuleType, tmp_path: Path) -> None:
    done = run_scratch_hook(probe, tmp_path / "scratch", "stderr", "collaborationspawn_agent")
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


# A stand-in for codex: it leaves a `sleep` in a session of its own, then exits, hangs or signals
# the process that started it.
STAND_IN = """\
import os
import signal
import subprocess
import sys
import time

mode, pid_file = sys.argv[1:3]
quiet = subprocess.DEVNULL
child = subprocess.Popen(
    ["sleep", "37"], start_new_session=True, stdin=quiet, stdout=quiet, stderr=quiet
)
with open(pid_file, "w", encoding="utf-8") as handle:
    handle.write(str(child.pid))
if mode != "exit":
    if mode != "hang":
        os.kill(os.getppid(), getattr(signal, mode))
    time.sleep(37)
"""


@pytest.fixture
def left_child(tmp_path: Path) -> Iterator[Path]:
    """Where the stand-in writes its child's pid; a child that survives the test is killed."""
    pid_file = tmp_path / "child.pid"
    yield pid_file
    if pid_file.exists():
        pid = int(pid_file.read_text())
        if reaping.command_line(pid) == "sleep 37":
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        reaping.reap(pid)


@pytest.fixture
def stand_in(probe: ModuleType, tmp_path: Path, left_child: Path) -> Callable[[str], object]:
    """Run the stand-in through `run_scratch`, in a scratch root of its own."""
    program = tmp_path / "stand_in.py"
    program.write_text(STAND_IN)
    scratch = probe.Scratch(tmp_path / "scratch")
    scratch.root.mkdir()
    scratch.make()

    def run(mode: str) -> object:
        argv = [sys.executable, "-I", str(program), mode, str(left_child)]
        return probe.run_scratch(argv, scratch, {"PATH": "/usr/bin:/bin"})

    return run


def test_a_child_left_after_a_normal_exit_fails_the_run(
    probe: ModuleType, stand_in: Callable[[str], object], left_child: Path
) -> None:
    with pytest.raises(probe.ProbeError) as failure:
        stand_in("exit")
    pid = int(left_child.read_text())
    assert f"{pid} sleep 37" in str(failure.value)
    assert reaping.wait_until_dead(pid)


def test_an_interrupt_reaches_the_caller_and_the_child_is_killed(
    stand_in: Callable[[str], object], left_child: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with pytest.raises(KeyboardInterrupt):
            stand_in("SIGINT")
    finally:
        signal.signal(signal.SIGINT, previous)
    pid = int(left_child.read_text())
    assert reaping.wait_until_dead(pid)
    assert f"{pid} sleep 37" in capsys.readouterr().out


def test_a_timeout_reaches_the_caller_and_the_child_is_killed(
    probe: ModuleType,
    stand_in: Callable[[str], object],
    left_child: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(probe, "RUN_SECONDS", 2.0)
    with pytest.raises(subprocess.TimeoutExpired):
        stand_in("hang")
    assert reaping.wait_until_dead(int(left_child.read_text()))


# A probe process whose only case runs the stand-in in a real scratch session.
DRIVER = """\
import sys

sys.path.insert(0, sys.argv[1])
import native_runtime as probe

stand_in, mode, pid_file = sys.argv[2:5]


def case():
    with probe.scratch_session(probe.reply_script("unused")) as session:
        argv = [sys.executable, "-I", stand_in, mode, pid_file]
        probe.run_scratch(argv, session.scratch, session.env)


probe.search_path = lambda: "/usr/bin:/bin"
probe.codex_version = lambda: "stand-in"
probe.CASES = (("stand-in", case, "unused"),)
raise SystemExit(probe.main())
"""


@pytest.mark.parametrize("signum", [signal.SIGTERM, signal.SIGHUP], ids=["term", "hup"])
def test_a_signalled_probe_leaves_no_child_and_no_scratch_folder(
    tmp_path: Path, left_child: Path, signum: signal.Signals
) -> None:
    (tmp_path / "stand_in.py").write_text(STAND_IN)
    (tmp_path / "driver.py").write_text(DRIVER)
    with tempfile.TemporaryDirectory(dir=tmp_path) as folder:
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(tmp_path / "driver-home"),
            "CODEX_HOME": str(tmp_path / "no-codex-home"),
            "TMPDIR": folder,
        }
        argv = [sys.executable, "-I", str(tmp_path / "driver.py"), str(REPO / "codex/probes")]
        argv += [str(tmp_path / "stand_in.py"), signum.name, str(left_child)]
        # Not `reaping.run_reaped`: its sweep would kill the very child this test looks for.
        with (tmp_path / "output").open("w") as output:
            driver = subprocess.Popen(
                argv,
                env=env,
                cwd=tmp_path,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                start_new_session=True,
            )
            try:
                code = driver.wait(timeout=30)
            finally:
                reaping.kill_group(driver.pid)
                driver.wait(timeout=5)
        assert code == 128 + signum, (tmp_path / "output").read_text()
        assert reaping.wait_until_dead(int(left_child.read_text()))
        assert list(Path(folder).iterdir()) == []


# Above the largest pid the kernel gives out, so no real process is behind them.
NO_SUCH_PID = 2**22 + 1


def test_processes_that_appear_after_a_kill_are_killed_too(
    probe: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans = iter([[NO_SUCH_PID], [NO_SUCH_PID + 1], []])
    kills: list[tuple[int, int]] = []
    monkeypatch.setattr(probe, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(probe, "processes_using", lambda _root: next(scans))
    monkeypatch.setattr(probe.os, "kill", lambda pid, signum: kills.append((pid, signum)))
    left = probe.end_processes(tmp_path)
    assert kills == [(NO_SUCH_PID, signal.SIGKILL), (NO_SUCH_PID + 1, signal.SIGKILL)]
    assert sorted(left.killed) == [NO_SUCH_PID, NO_SUCH_PID + 1]
    assert left.running == []


def test_an_interrupt_while_waiting_for_processes_to_settle_still_kills_them(
    probe: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scans = iter([None, [NO_SUCH_PID], []])
    kills: list[int] = []

    def scan(_root: Path) -> list[int]:
        if (found := next(scans)) is None:
            raise KeyboardInterrupt
        return found

    monkeypatch.setattr(probe, "processes_using", scan)
    monkeypatch.setattr(probe.os, "kill", lambda pid, _signum: kills.append(pid))
    with pytest.raises(KeyboardInterrupt):
        probe.end_processes(tmp_path)
    assert kills == [NO_SUCH_PID]
    assert f"sent KILL: {NO_SUCH_PID}" in capsys.readouterr().out


def test_killing_is_bounded_and_says_what_is_still_running(
    probe: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kills: list[int] = []
    monkeypatch.setattr(probe, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(probe, "KILL_PAUSE", 0.0)
    monkeypatch.setattr(probe, "processes_using", lambda _root: [NO_SUCH_PID])
    monkeypatch.setattr(probe.os, "kill", lambda pid, _signum: kills.append(pid))
    left = probe.end_processes(tmp_path)
    assert len(kills) == probe.KILL_ROUNDS
    assert left.running == [NO_SUCH_PID]
    assert f"still running: {NO_SUCH_PID}" in str(left)


def test_main_runs_every_case_and_returns_one_when_one_failed(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[str] = []

    def fails() -> None:
        raise probe.ProbeError("no marker")

    def times_out() -> None:
        raise subprocess.TimeoutExpired(["codex"], 60)

    cases = (
        ("one", fails, "unused"),
        ("two", times_out, "unused"),
        ("three", lambda: ran.append("three"), "fine"),
    )
    monkeypatch.setattr(probe, "codex_version", lambda: "stand-in")
    monkeypatch.setattr(probe, "CASES", cases)
    assert probe.main() == 1
    assert ran == ["three"]
    assert capsys.readouterr().out.splitlines() == [
        "stand-in",
        "FAIL one: no marker",
        "FAIL two: codex did not finish in 60 s",
        "PASS three: fine",
        "1/3 cases passed",
    ]


def test_main_handles_termination_only_while_it_runs_and_keeps_an_ignored_signal(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    during: list[object] = []

    def case() -> None:
        during.extend([signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGHUP)])

    monkeypatch.setattr(probe, "codex_version", lambda: "stand-in")
    monkeypatch.setattr(probe, "CASES", (("one", case, "fine"),))
    hangup = signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        before = signal.getsignal(signal.SIGTERM)
        assert probe.main() == 0
        assert signal.getsignal(signal.SIGTERM) == before
    finally:
        signal.signal(signal.SIGHUP, hangup)
    assert callable(during[0])
    assert during[0] != before
    assert during[1] == signal.SIG_IGN


def test_a_second_signal_does_not_cut_the_cleanup_short(probe: ModuleType) -> None:
    with probe.exit_on_termination():
        # Unhandled, the signal would end the test run.
        assert callable(signal.getsignal(signal.SIGTERM))
        with pytest.raises(SystemExit) as stopped:
            signal.raise_signal(signal.SIGTERM)
        signal.raise_signal(signal.SIGTERM)
    assert stopped.value.code == 128 + signal.SIGTERM


def send(url: str, method: str, target: str) -> int:
    connection = http.client.HTTPConnection(url.removeprefix("http://"), timeout=10)
    try:
        connection.request(method, target)
        return connection.getresponse().status
    finally:
        connection.close()


@pytest.mark.parametrize(
    ("method", "target"),
    [
        ("CONNECT", "example.com:443"),
        ("GET", "http://example.com/models"),
        ("POST", "http://example.com/v1/responses"),
    ],
)
def test_the_provider_refuses_and_records_a_request_for_another_host(
    probe: ModuleType, method: str, target: str
) -> None:
    with probe.serving(probe.reply_script("unused")) as provider:
        status = send(provider.url, method, target)
    assert status == 403
    assert provider.refused == [f"{method} {target}"]
    assert provider.requests == []


def test_a_refused_outbound_request_fails_the_case(
    probe: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "search_path", lambda: "/usr/bin:/bin")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with (
        pytest.raises(probe.ProbeError, match=r"CONNECT example\.com:443"),
        probe.scratch_session(probe.reply_script("unused")) as session,
    ):
        send(session.provider.url, "CONNECT", "example.com:443")
