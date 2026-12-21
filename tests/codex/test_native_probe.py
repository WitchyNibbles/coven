"""Deterministic probe contracts, without starting Codex or a provider."""

import json
import shlex
import subprocess
import tomllib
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
        wrong = [dict(hook) for hook in hooks]
        wrong[index]["agent_id"] = "other"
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
