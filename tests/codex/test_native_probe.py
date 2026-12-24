"""Deterministic probe contracts, without starting Codex or a provider."""

import contextlib
import errno
import http.client
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import tomllib
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import ModuleType

import pytest
import reaping
from support import REPO, load_module


@pytest.fixture(scope="module")
def probe() -> ModuleType:
    path = REPO / "codex/probes/native_runtime.py"
    return load_module(path, "native_probe_test", register=True, restore_path=True)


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


def test_hooks_must_see_both_agent_tools(probe: ModuleType) -> None:
    hooks = [
        {"hook_event_name": "PreToolUse", "tool_name": "collaborationspawn_agent"},
        {"hook_event_name": "PreToolUse", "tool_name": "collaborationwait_agent"},
    ]
    probe.verify_agent_tool_hooks(hooks)
    for seen in (hooks[:1], hooks[1:], [hooks[0], dict(hooks[1], hook_event_name="Other")]):
        with pytest.raises(probe.ProbeError):
            probe.verify_agent_tool_hooks(seen)


def test_the_parents_events_must_not_show_the_childs_command(probe: ModuleType) -> None:
    spawn = {"type": "item.completed", "item": {"type": "collab_tool_call"}}
    probe.verify_child_command_hidden([spawn])
    ran = {"type": "item.started", "item": {"type": "command_execution"}}
    with pytest.raises(probe.ProbeError):
        probe.verify_child_command_hidden([spawn, ran])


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


def test_codex_environment_turns_off_gh_usage_data(probe: ModuleType, tmp_path: Path) -> None:
    env = probe.scratch_environment(probe.Scratch(tmp_path), "http://127.0.0.1:1", "/usr/bin")
    assert env["GH_TELEMETRY"] == "false"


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
with open(pid_file + ".parent", "w", encoding="utf-8") as handle:
    handle.write(str(os.getpid()))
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
    """Where the stand-in writes its child's pid; both are killed if they survive the test."""
    pid_file = tmp_path / "child.pid"
    yield pid_file
    # The stand-in first; its own command line names the pid file.
    for file, runs in ((Path(f"{pid_file}.parent"), str(pid_file)), (pid_file, "sleep 37")):
        if file.exists():
            pid = int(file.read_text())
            if runs in reaping.command_line(pid):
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


# A probe process whose only case runs the stand-in in a real scratch session. The signal comes from
# the stand-in, or from the probe itself around its first call of the named function.
DRIVER = """\
import os
import shutil
import signal
import sys
import tempfile

sys.path.insert(0, sys.argv[1])
import native_runtime as probe

stand_in, pid_file, moment, name = sys.argv[2:6]
signum = getattr(signal, name)
# Whatever the test run itself ignores, this process starts with the usual handlers.
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
signal.signal(signal.SIGHUP, signal.SIG_DFL)


def case():
    with probe.scratch_session(probe.reply_script("unused")) as session:
        mode = name if moment in ("run", "run-then-failed-removal") else "exit"
        argv = [sys.executable, "-I", stand_in, mode, pid_file]
        probe.run_scratch(argv, session.scratch, session.env)


def fail(*args, **kwargs):
    raise PermissionError("not yours")


def signal_after_mkdtemp(*args, **kwargs):
    folder = make_folder(*args, **kwargs)
    os.kill(os.getpid(), signum)
    return folder


def signal_before(owner, function):
    call, pending = getattr(owner, function), [signum]

    def signalled(*args, **kwargs):
        if pending:
            os.kill(os.getpid(), pending.pop())
        return call(*args, **kwargs)

    setattr(owner, function, signalled)


# No scan while the processes settle, so the first scan is the final one.
probe.SETTLE_SECONDS = 0.0
if moment == "cleanup-start":
    signal_before(probe, "end_processes")
if moment == "final-scan":
    signal_before(probe, "processes_using")
if moment == "kill-round":
    signal_before(probe, "command_line")
if moment == "provider-stop":
    signal_before(probe.Provider, "shutdown")
if moment == "folder-removal":
    signal_before(shutil, "rmtree")
if moment == "run-then-failed-removal":
    os.rmdir = os.chmod = fail  # `tempfile` answers the first with the second
if moment == "folder-creation":
    make_folder, tempfile.mkdtemp = tempfile.mkdtemp, signal_after_mkdtemp
probe.search_path = lambda: "/usr/bin:/bin"
probe.codex_version = lambda: "stand-in"
probe.CASES = (("stand-in", case, "unused"), ("next", lambda: None, "unused"))
raise SystemExit(probe.main())
"""


@pytest.fixture
def signalled_probe(
    tmp_path: Path, left_child: Path
) -> Callable[[str, signal.Signals], tuple[int, str, list[str]]]:
    """Run the driver; its exit code, its output and what it left in the temporary directory."""
    (tmp_path / "stand_in.py").write_text(STAND_IN)
    (tmp_path / "driver.py").write_text(DRIVER)

    def run(moment: str, signum: signal.Signals) -> tuple[int, str, list[str]]:
        with tempfile.TemporaryDirectory(dir=tmp_path) as folder:
            env = {
                "PATH": "/usr/bin:/bin",
                "HOME": str(tmp_path / "driver-home"),
                "CODEX_HOME": str(tmp_path / "no-codex-home"),
                "TMPDIR": folder,
            }
            argv = [sys.executable, "-I", str(tmp_path / "driver.py"), str(REPO / "codex/probes")]
            argv += [str(tmp_path / "stand_in.py"), str(left_child), moment, signum.name]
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
            return code, (tmp_path / "output").read_text(), os.listdir(folder)

    return run


@pytest.mark.parametrize(
    "signum", [signal.SIGTERM, signal.SIGHUP, signal.SIGINT], ids=["term", "hup", "int"]
)
@pytest.mark.parametrize(
    "moment",
    ["run", "cleanup-start", "final-scan", "kill-round", "provider-stop", "folder-removal"],
)
def test_a_signalled_probe_leaves_no_child_and_no_scratch_folder(
    signalled_probe: Callable[[str, signal.Signals], tuple[int, str, list[str]]],
    left_child: Path,
    moment: str,
    signum: signal.Signals,
) -> None:
    code, output, left = signalled_probe(moment, signum)
    # Python ends itself by SIGINT, which a shell reports as 130.
    assert code == (-signum if signum == signal.SIGINT else 128 + signum), output
    pid = int(left_child.read_text())
    assert reaping.wait_until_dead(pid)
    assert f"{pid} sleep 37" in output
    assert "PASS next" not in output
    assert left == []


def test_a_signal_while_the_scratch_folder_is_made_leaves_none(
    signalled_probe: Callable[[str, signal.Signals], tuple[int, str, list[str]]],
) -> None:
    code, output, left = signalled_probe("folder-creation", signal.SIGTERM)
    assert code == 128 + signal.SIGTERM, output
    assert "PASS next" not in output
    assert left == []


def test_a_folder_that_cannot_be_removed_does_not_replace_the_signal(
    signalled_probe: Callable[[str, signal.Signals], tuple[int, str, list[str]]],
) -> None:
    code, output, left = signalled_probe("run-then-failed-removal", signal.SIGTERM)
    assert code == 128 + signal.SIGTERM, output
    assert "PASS next" not in output
    assert len(left) == 1
    notes = [line for line in output.splitlines() if line.startswith("NOTE could not remove ")]
    assert [Path(note).name for note in notes] == left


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


def test_a_signal_held_during_the_cleanup_does_not_hide_a_survivor(
    probe: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pending = [signal.SIGINT]

    def scan(_root: Path) -> list[int]:
        if pending:
            signal.raise_signal(pending.pop())
        return [NO_SUCH_PID]

    monkeypatch.setattr(probe, "SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(probe, "KILL_PAUSE", 0.0)
    monkeypatch.setattr(probe, "processes_using", scan)
    monkeypatch.setattr(probe.os, "kill", lambda _pid, _signum: None)
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with pytest.raises(KeyboardInterrupt):
            probe.end_processes(tmp_path)
    finally:
        signal.signal(signal.SIGINT, previous)
    assert f"still running: {NO_SUCH_PID}" in capsys.readouterr().out


def test_a_signal_that_comes_as_the_hold_starts_does_not_skip_the_block(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_mask = signal.pthread_sigmask

    def interrupted(how: int, mask: Iterable[int]) -> object:
        """As CPython does for a signal it has already taken: change the mask, then raise."""
        before = set_mask(how, mask)
        if mask == probe.HELD_SIGNALS:
            raise KeyboardInterrupt
        return before

    blocked = set_mask(signal.SIG_BLOCK, ())
    during: list[object] = []
    monkeypatch.setattr(probe.signal, "pthread_sigmask", interrupted)
    with pytest.raises(KeyboardInterrupt), probe.signals_held():
        during.append(set_mask(signal.SIG_BLOCK, ()))
    assert during == [blocked | set(probe.HELD_SIGNALS)]
    assert set_mask(signal.SIG_BLOCK, ()) == blocked


def held_and_blocked(probe: ModuleType, status: str) -> set[signal.Signals]:
    """Which of the signals the probe holds are blocked, by the `SigBlk` line of a /proc status."""
    line = next(line for line in status.splitlines() if line.startswith("SigBlk:"))
    mask = int(line.split()[1], 16)
    return {signum for signum in probe.HELD_SIGNALS if mask >> (signum - 1) & 1}


def test_the_provider_thread_takes_none_of_the_held_signals(probe: ModuleType) -> None:
    before = set(threading.enumerate())
    with probe.serving(probe.reply_script("unused")) as provider:
        # An answer shows that the thread is past its start.
        assert send(provider.url, "GET", "/v1/models") == 200
        threads = [thread for thread in threading.enumerate() if thread not in before]
        statuses = [
            Path(f"/proc/self/task/{thread.native_id}/status").read_text()
            for thread in threads
            if thread.daemon
        ]
    assert [held_and_blocked(probe, status) for status in statuses] == [set(probe.HELD_SIGNALS)]


def test_a_process_started_after_a_cleanup_has_no_signal_blocked(
    probe: ModuleType, tmp_path: Path
) -> None:
    scratch = probe.Scratch(tmp_path / "scratch")
    scratch.root.mkdir()
    scratch.make()
    probe.end_processes(scratch.root)
    status = probe.run_scratch(["cat", "/proc/self/status"], scratch, {"PATH": "/usr/bin:/bin"})
    assert held_and_blocked(probe, status.stdout) == set()


def test_a_non_zero_exit_fails_the_run_with_what_codex_said(
    probe: ModuleType, tmp_path: Path
) -> None:
    scratch = probe.Scratch(tmp_path / "scratch")
    scratch.root.mkdir()
    scratch.make()
    argv = [sys.executable, "-I", "-c", "import sys; sys.stderr.write('broke'); sys.exit(3)"]
    with pytest.raises(probe.ProbeError, match=r"^codex exited 3: broke$"):
        probe.run_scratch(argv, scratch, {"PATH": "/usr/bin:/bin"})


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


@pytest.fixture
def stand_in_case(
    probe: ModuleType, tmp_path: Path, left_child: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Make `main` run one case, a stand-in in a scratch session; where its folder will be."""
    program = tmp_path / "stand_in.py"
    program.write_text(STAND_IN)
    folders = tmp_path / "folders"
    folders.mkdir()

    def case() -> None:
        with probe.scratch_session(probe.reply_script("unused")) as session:
            argv = [sys.executable, "-I", str(program), "exit", str(left_child)]
            probe.run_scratch(argv, session.scratch, session.env)

    monkeypatch.setattr(probe, "search_path", lambda: "/usr/bin:/bin")
    monkeypatch.setattr(probe, "codex_version", lambda: "stand-in")
    monkeypatch.setattr(probe, "CASES", (("one", case, "fine"),))
    monkeypatch.setattr(tempfile, "tempdir", str(folders))
    return folders


def test_a_process_that_only_the_last_scan_finds_fails_the_case(
    probe: ModuleType,
    stand_in_case: Path,
    left_child: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    end_processes = probe.end_processes
    missed = [probe.Leftovers({}, [])]
    monkeypatch.setattr(
        probe, "end_processes", lambda root: missed.pop() if missed else end_processes(root)
    )
    code = probe.main()
    pid = int(left_child.read_text())
    assert reaping.wait_until_dead(pid)
    failure = f"1 process(es) outlived codex and were sent KILL: {pid} sleep 37"
    assert capsys.readouterr().out.splitlines()[1:] == [
        f"NOTE {failure}",
        f"FAIL one: {failure}",
        "0/1 cases passed",
    ]
    assert code == 1
    assert list(stand_in_case.iterdir()) == []


def test_a_folder_that_cannot_be_removed_fails_the_case_and_keeps_only_what_must_stay(
    probe: ModuleType,
    stand_in_case: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    rmdir = os.rmdir

    def refuse_home(path: str, *, dir_fd: int | None = None) -> None:
        if Path(path).name == "home":
            raise OSError(errno.EBUSY, "busy", path)
        rmdir(path, dir_fd=dir_fd)

    monkeypatch.setattr(probe, "run_scratch", lambda *_args: None)
    monkeypatch.setattr(os, "rmdir", refuse_home)
    code = probe.main()
    [folder] = stand_in_case.iterdir()
    assert [entry.name for entry in folder.iterdir()] == ["home"]
    assert capsys.readouterr().out.splitlines()[1:] == [
        f"NOTE could not remove {folder}",
        f"FAIL one: could not remove {folder}",
        "0/1 cases passed",
    ]
    assert code == 1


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


def test_the_provider_answers_a_model_request_from_its_script(probe: ModuleType) -> None:
    inputs = [{"type": "message", "role": "user", "content": "Reply DONE."}]
    with probe.serving(probe.reply_script("DONE")) as provider:
        host = provider.url.removeprefix("http://")
        with contextlib.closing(http.client.HTTPConnection(host, timeout=10)) as connection:
            connection.request("POST", "/v1/responses", json.dumps({"input": inputs}))
            response = connection.getresponse()
            kind, body = response.getheader("Content-Type"), response.read()
    assert (response.status, kind) == (200, "text/event-stream")
    assert body == probe.response_packets(probe.message("DONE", 1), 1)
    assert provider.requests == [inputs]
    assert provider.refused == []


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


# -- failed hooks, plugins, what no hook sees, the sandbox and forks ------------------------------
# The records have the shapes Codex CLI 0.179.0 gave.

FAILED_HOOK = (
    "Script error:\nCommand blocked by PreToolUse hook: PreToolUse hook failed. "
    "This hook is configured to block continuation on failure"
)


def pre_tool_use(folder: Path, command: str, **more: object) -> dict[str, object]:
    return {
        "session_id": "one",
        "cwd": str(folder),
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        **more,
    }


def test_a_failed_hooks_block_is_told_from_a_denial(probe: ModuleType) -> None:
    failed = tool_output("Script failed\n", FAILED_HOOK)
    denied = tool_output(
        "Script failed\n", f"Command blocked by PreToolUse hook: {probe.DENY_REASON}"
    )
    probe.verify_tool_result(failed, False, probe.FAILED_TEXT)
    for inputs in (denied, tool_output("Script completed\n")):
        with pytest.raises(probe.ProbeError):
            probe.verify_tool_result(inputs, False, probe.FAILED_TEXT)


def test_a_skipped_hook_means_the_call_ran_and_no_hook_saw_it(
    probe: ModuleType, tmp_path: Path
) -> None:
    marker = tmp_path / "marker.txt"
    marker.write_text(probe.PAYLOAD)
    started = {"hook_event_name": "SessionStart", "session_id": "one"}
    probe.verify_skipped([], marker)
    probe.verify_skipped([started], marker)
    with pytest.raises(probe.ProbeError):
        probe.verify_skipped([pre_tool_use(tmp_path, probe.SHELL_COMMAND)], marker)
    marker.unlink()
    with pytest.raises(probe.ProbeError):
        probe.verify_skipped([], marker)


def test_a_changed_plugin_must_refuse_the_call_without_running_the_hook(
    probe: ModuleType, tmp_path: Path
) -> None:
    marker = tmp_path / "marker.txt"
    refused = tool_output("Script failed\n", FAILED_HOOK)
    probe.verify_refused_unheard([], marker, refused)
    heard = [pre_tool_use(tmp_path, probe.SHELL_COMMAND)]
    with pytest.raises(probe.ProbeError):
        probe.verify_refused_unheard(heard, marker, refused)
    with pytest.raises(probe.ProbeError):
        probe.verify_refused_unheard([], marker, tool_output("Script completed\n"))
    marker.write_text(probe.PAYLOAD)
    with pytest.raises(probe.ProbeError):
        probe.verify_refused_unheard([], marker, refused)


def test_typed_text_must_run_and_reach_no_hook(probe: ModuleType, tmp_path: Path) -> None:
    marker = tmp_path / "marker.txt"
    marker.write_text(probe.PAYLOAD)
    opened = pre_tool_use(tmp_path, "sh")
    probe.verify_typed_unseen([opened], marker)
    typed = pre_tool_use(tmp_path, probe.SHELL_COMMAND)
    other_name = dict(opened, tool_name="write_stdin", tool_input={"chars": probe.TYPED})
    for hooks in ([], [opened, typed], [opened, other_name]):
        with pytest.raises(probe.ProbeError):
            probe.verify_typed_unseen(hooks, marker)
    marker.unlink()
    with pytest.raises(probe.ProbeError):
        probe.verify_typed_unseen([opened], marker)


def test_a_rewritten_command_must_run_and_reach_no_hook(probe: ModuleType, tmp_path: Path) -> None:
    marker = tmp_path / "marker.txt"
    marker.write_text(probe.REWRITTEN)
    original = pre_tool_use(tmp_path, probe.SHELL_COMMAND)
    probe.verify_rewrite_unseen([original], marker)
    rewritten = pre_tool_use(tmp_path, probe.REWRITE_COMMAND)
    for hooks in ([], [original, rewritten]):
        with pytest.raises(probe.ProbeError):
            probe.verify_rewrite_unseen(hooks, marker)
    marker.write_text(probe.PAYLOAD)
    with pytest.raises(probe.ProbeError):
        probe.verify_rewrite_unseen([original], marker)


def test_the_environment_policy_must_change_the_commands_home_only(
    probe: ModuleType, tmp_path: Path
) -> None:
    marker = tmp_path / "marker.txt"
    hooks_home, commands_home = tmp_path / "home", tmp_path / "elsewhere"
    marker.write_text(str(commands_home))
    seen = pre_tool_use(tmp_path, probe.HOME_COMMAND, probe_home=str(hooks_home))
    probe.verify_policy_unseen([seen], marker, hooks_home, commands_home)
    for hooks in ([], [dict(seen, probe_home=str(commands_home))]):
        with pytest.raises(probe.ProbeError):
            probe.verify_policy_unseen(hooks, marker, hooks_home, commands_home)
    marker.write_text(str(hooks_home))
    with pytest.raises(probe.ProbeError):
        probe.verify_policy_unseen([seen], marker, hooks_home, commands_home)
    marker.unlink()
    with pytest.raises(probe.ProbeError):
        probe.verify_policy_unseen([seen], marker, hooks_home, commands_home)


def test_the_sandbox_check_needs_the_workspace_write_and_no_protected_one(
    probe: ModuleType, tmp_path: Path
) -> None:
    workspace, store, config = (tmp_path / name for name in ("work", "store", "config"))
    with pytest.raises(probe.ProbeError):
        probe.verify_sandbox([store, config], workspace, written=False)
    workspace.touch()
    probe.verify_sandbox([store, config], workspace, written=False)
    with pytest.raises(probe.ProbeError):
        probe.verify_sandbox([store, config], workspace, written=True)
    store.touch()
    for written in (False, True):
        with pytest.raises(probe.ProbeError):
            probe.verify_sandbox([store, config], workspace, written=written)
    config.touch()
    probe.verify_sandbox([store, config], workspace, written=True)


def test_a_fork_needs_a_new_session_and_a_transcript_that_names_the_parent(
    probe: ModuleType,
) -> None:
    hooks = [session_start("startup", "parent"), session_start("fork", "child")]

    def first_line(kind: str, forked_from: str) -> str:
        payload = {"session_id": "child", "id": "child", "forked_from_id": forked_from}
        return json.dumps({"ordinal": 0, "type": kind, "payload": payload})

    probe.verify_fork("parent", hooks, first_line("session_meta", "parent"))
    good = first_line("session_meta", "parent")
    wrong = (
        ([hooks[0], session_start("fork", "parent")], good),
        ([hooks[0], session_start("startup", "child")], good),
        (hooks[:1], good),
        (hooks, first_line("session_meta", "other")),
        (hooks, first_line("turn_context", "parent")),
        (hooks, "[]"),
    )
    for seen, line in wrong:
        with pytest.raises(probe.ProbeError):
            probe.verify_fork("parent", seen, line)


def listed_hooks(*hooks: dict[str, object]) -> dict[str, object]:
    return {"data": [{"cwd": "/w", "hooks": list(hooks), "warnings": [], "errors": []}]}


def listed_hook(event: str) -> dict[str, object]:
    return {
        "key": f"probe@probe-market:hooks/hooks.json:{event}:0:0",
        "currentHash": f"sha256:{event}/sha256:files",
        "trustStatus": "untrusted",
    }


def test_the_trust_entries_are_each_listed_hook_and_its_hash(probe: ModuleType) -> None:
    hooks = (listed_hook("pre_tool_use"), listed_hook("session_start"))
    assert probe.hook_trust(listed_hooks(*hooks)) == {
        hook["key"]: {"trusted_hash": hook["currentHash"]} for hook in hooks
    }
    for listed in (listed_hooks(), {}, listed_hooks({"key": "no-hash"})):
        with pytest.raises(probe.ProbeError):
            probe.hook_trust(listed)


def test_a_turn_status_is_read_from_the_thread(probe: ModuleType) -> None:
    turns = [{"id": "a", "status": "completed"}, {"id": "b", "status": "inProgress"}]
    assert probe.turn_status({"thread": {"turns": turns}}, "b") == "inProgress"
    assert probe.turn_status({"thread": {"turns": turns}}, "c") is None


class StandInServer:
    """Answers each method with its next recorded result."""

    def __init__(self, answers: dict[str, list[dict[str, object] | Exception]]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, object]] = []

    def call(self, method: str, params: object = None) -> dict[str, object]:
        self.calls.append((method, params))
        if isinstance(answer := self.answers[method].pop(0), Exception):
            raise answer
        return answer


@pytest.fixture
def scratch_in(probe: ModuleType, tmp_path: Path) -> object:
    scratch = probe.Scratch(tmp_path / "scratch")
    scratch.root.mkdir()
    scratch.make()
    return scratch


def session_on(probe: ModuleType, scratch: object, home: object) -> object:
    env = {} if home is None else {"CODEX_HOME": str(home)}
    return probe.Session(scratch, None, env)


def stand_in_app_server(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch, server: StandInServer
) -> list[object]:
    """Put `server` where the probe would start `codex app-server`; what it was started with."""
    started: list[object] = []

    @contextlib.contextmanager
    def app_server(argv: list[str], **kwargs: object) -> Iterator[StandInServer]:
        started.append((argv, kwargs["env"]))
        yield server

    monkeypatch.setattr(probe, "app_server", app_server)
    monkeypatch.setattr(probe, "installed", lambda program: program)
    return started


def test_trust_writes_each_current_hash_into_the_scratch_config(
    probe: ModuleType, scratch_in: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "private_etc", lambda _scratch: [])
    hook = listed_hook("pre_tool_use")
    server = StandInServer({"hooks/list": [listed_hooks(hook)], "config/batchWrite": [{}]})
    session = session_on(probe, scratch_in, scratch_in.codex_home)
    started = stand_in_app_server(probe, monkeypatch, server)
    probe.trust_hooks(session)
    assert started == [(["codex", "app-server"], session.env)]
    edit = {
        "keyPath": "hooks.state",
        "value": {hook["key"]: {"trusted_hash": hook["currentHash"]}},
        "mergeStrategy": "upsert",
    }
    assert server.calls == [
        ("hooks/list", {"cwds": [str(scratch_in.work)]}),
        ("config/batchWrite", {"edits": [edit], "reloadUserConfig": True}),
    ]


@pytest.mark.parametrize("where", ["beside", "parent-path", "link", "unset"])
def test_trust_is_refused_outside_the_scratch_home(
    probe: ModuleType,
    scratch_in: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    outside = tmp_path / "users-codex"
    outside.mkdir()
    link = scratch_in.root / "link"
    link.symlink_to(outside)
    homes = {
        "beside": outside,
        "parent-path": scratch_in.root / ".." / "users-codex",
        "link": link,
        "unset": None,
    }
    started = stand_in_app_server(probe, monkeypatch, StandInServer({}))
    with pytest.raises(probe.ProbeError, match="outside the scratch folder"):
        probe.trust_hooks(session_on(probe, scratch_in, homes[where]))
    assert started == []


def test_the_scratch_plugin_is_added_through_the_cli(
    probe: ModuleType, scratch_in: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe, "private_etc", lambda _scratch: [])
    ran: list[list[str]] = []
    monkeypatch.setattr(probe, "installed", lambda program: program)
    monkeypatch.setattr(probe, "run_scratch", lambda argv, _scratch, _env: ran.append(argv))
    probe.scratch_plugin(session_on(probe, scratch_in, scratch_in.codex_home), Path("/source"))
    assert ran == [
        ["codex", "plugin", "marketplace", "add", "/source"],
        ["codex", "plugin", "add", "probe@probe-market", "--json"],
    ]


def test_codex_finds_the_scratch_folder_at_etc_codex_when_bubblewrap_works(
    probe: ModuleType, scratch_in: object, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs = tmp_path / "programs"
    programs.mkdir()
    for name in ("codex", "bwrap"):
        (programs / name).write_text("#!/bin/sh\n")
        (programs / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(programs))

    argv = probe.codex_argv(scratch_in, "exec", "x")

    end = argv.index("--")
    options, command = argv[:end], argv[end + 1 :]
    assert options[0] == str(programs / "bwrap")
    # The scratch folder comes after the empty /etc that hides the real one.
    assert options[-3:] == ["--bind", str(scratch_in.etc), "/etc/codex"]
    assert options.index("--tmpfs") < len(options) - 3
    assert command == [str(programs / "codex"), "exec", "x"]


@pytest.mark.parametrize("works", [False, None], ids=["not allowed", "missing"])
def test_codex_runs_as_it_is_without_a_working_bubblewrap(
    probe: ModuleType,
    scratch_in: object,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    works: bool | None,
) -> None:
    (tmp_path / "codex").write_text("#!/bin/sh\n")
    (tmp_path / "codex").chmod(0o755)
    if works is False:
        (tmp_path / "bwrap").write_text("#!/bin/sh\nexit 1\n")
        (tmp_path / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))

    assert probe.codex_argv(scratch_in, "exec") == [str(tmp_path / "codex"), "exec"]


def test_the_written_plugin_has_the_layout_codex_installs(
    probe: ModuleType, tmp_path: Path
) -> None:
    source = probe.write_plugin(
        tmp_path / "source", tmp_path / "log", "allow", ("SessionStart", "PreToolUse"), "1.1.0"
    )
    market = json.loads((source / ".agents/plugins/marketplace.json").read_text())
    assert market["name"] == "probe-market"
    assert [plugin["name"] for plugin in market["plugins"]] == ["probe"]
    plugin = source / market["plugins"][0]["source"]["path"]
    manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_text())
    assert (manifest["version"], manifest["hooks"]) == ("1.1.0", "./hooks/hooks.json")
    hooks = json.loads((plugin / manifest["hooks"]).read_text())["hooks"]
    pre = hooks["PreToolUse"][0]["hooks"][0]
    start = hooks["SessionStart"][0]["hooks"][0]
    assert pre["onFailure"] == "block"
    assert "onFailure" not in start
    assert '"${PLUGIN_ROOT}/hook.py" allow ' in pre["command"]
    assert (plugin / "hook.py").is_file()
    assert (plugin / probe.OTHER_FILE).is_file()


def test_only_a_plugin_config_turns_plugins_on(probe: ModuleType) -> None:
    config = tomllib.loads(probe.config_toml("http://127.0.0.1:1", plugins=True))
    assert config["features"]["plugins"] is True
    assert config["features"]["remote_plugin"] is False


@pytest.mark.parametrize("host", ["github.com", "api.github.com", "chatgpt.com"])
def test_a_plugin_session_accepts_what_plugins_ask_for_and_nothing_else(
    probe: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    monkeypatch.setattr(probe, "search_path", lambda: "/usr/bin:/bin")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with probe.scratch_session(probe.reply_script("unused"), plugins=True) as session:
        assert send(session.provider.url, "CONNECT", f"{host}:443") == 403
        assert not (session.scratch.codex_home / "hooks.json").exists()
    for plugins, target in ((False, f"{host}:443"), (True, "example.com:443")):
        with (
            pytest.raises(probe.ProbeError, match="tried to leave the machine"),
            probe.scratch_session(probe.reply_script("unused"), plugins=plugins) as session,
        ):
            send(session.provider.url, "CONNECT", target)


def test_an_app_server_turn_is_waited_for_until_it_completes(
    probe: ModuleType,
) -> None:
    reads = [
        {"thread": {"turns": []}},
        {"thread": {"turns": [{"id": "t", "status": "interrupted"}]}},
        {"thread": {"turns": [{"id": "t", "status": "completed"}]}},
    ]
    server = StandInServer({"turn/start": [{"turn": {"id": "t"}}], "thread/read": reads})
    probe.app_turn(server, "thread")
    assert [method for method, _params in server.calls] == ["turn/start", *["thread/read"] * 3]
    failed = {"thread": {"turns": [{"id": "t", "status": "failed"}]}}
    server = StandInServer({"turn/start": [{"turn": {"id": "t"}}], "thread/read": [failed]})
    with pytest.raises(probe.ProbeError):
        probe.app_turn(server, "thread")


def test_an_app_server_turn_that_stays_interrupted_is_reported_as_that(probe: ModuleType) -> None:
    interrupted = {"thread": {"turns": [{"id": "t", "status": "interrupted"}]}}
    late = probe.AppServerError("codex app-server did not answer thread/read")
    reads = [interrupted, late]
    server = StandInServer({"turn/start": [{"turn": {"id": "t"}}], "thread/read": reads})
    said = "last status 'interrupted': codex app-server did not answer thread/read"
    with pytest.raises(probe.ProbeError, match=said):
        probe.app_turn(server, "thread")


@pytest.mark.parametrize(
    ("mode", "answer"),
    [
        ("crash", (1, "", "")),
        ("badjson", (0, '{"hookSpecificOutput":\n', "")),
        ("stray-stderr", (2, "a stray line\n", "DENIED_BY_PROBE\n")),
    ],
)
def test_a_failing_scratch_hook_fails_as_its_mode_says(
    probe: ModuleType, tmp_path: Path, mode: str, answer: tuple[int, str, str]
) -> None:
    done = run_scratch_hook(probe, tmp_path / "scratch", mode, "Bash")
    assert (done.returncode, done.stdout, done.stderr) == answer
    assert len(probe.Scratch(tmp_path / "scratch").hooks()) == 1


def test_the_stray_json_hook_denies_after_a_line(probe: ModuleType, tmp_path: Path) -> None:
    done = run_scratch_hook(probe, tmp_path / "scratch", "stray-json", "Bash")
    stray, answer = done.stdout.splitlines()
    assert (done.returncode, stray) == (0, "a stray line")
    assert json.loads(answer)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_the_rewriting_hook_answers_with_the_other_command(
    probe: ModuleType, tmp_path: Path
) -> None:
    done = run_scratch_hook(probe, tmp_path / "scratch", "rewrite", "Bash")
    assert json.loads(done.stdout)["hookSpecificOutput"] == {
        "hookEventName": "PreToolUse",
        "permissionDecision": "allow",
        "updatedInput": {"command": probe.REWRITE_COMMAND},
    }


def test_the_home_hook_records_its_own_home(probe: ModuleType, tmp_path: Path) -> None:
    done = run_scratch_hook(probe, tmp_path / "scratch", "home", "Bash")
    [event] = probe.Scratch(tmp_path / "scratch").hooks()
    assert (done.returncode, done.stdout) == (0, "")
    assert event["probe_home"] == os.environ.get("HOME")


def test_the_probe_runs_40_cases_with_distinct_names(probe: ModuleType) -> None:
    names = [name for name, _case, _meaning in probe.CASES]
    assert len(names) == len(set(names)) == 40


def test_an_app_server_error_fails_its_case_and_the_rest_still_run(
    probe: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fails() -> None:
        raise probe.AppServerError("codex app-server did not answer hooks/list")

    cases = (("one", fails, "unused"), ("two", lambda: None, "fine"))
    monkeypatch.setattr(probe, "codex_version", lambda: "stand-in")
    monkeypatch.setattr(probe, "CASES", cases)
    assert probe.main() == 1
    assert capsys.readouterr().out.splitlines() == [
        "stand-in",
        "FAIL one: codex app-server did not answer hooks/list",
        "PASS two: fine",
        "1/2 cases passed",
    ]
