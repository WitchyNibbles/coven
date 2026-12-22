"""What the native probe calls, and what the observations must show to pass.

Pure checks over hook payloads, CLI events, provider requests and files.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

ROLE: Final = "coven-reviewer"
MARKER: Final = "marker.txt"
PAYLOAD: Final = "PROBE_OK"
SHELL_COMMAND: Final = f"printf %s {PAYLOAD} > {MARKER}"
PATCH: Final = f"*** Begin Patch\n*** Add File: {MARKER}\n+{PAYLOAD}\n*** End Patch\n"
DENY_REASON: Final = "DENIED_BY_PROBE"
BLOCKED_BY_HOOK: Final = "Command blocked by PreToolUse hook: "
BLOCK_TEXT: Final = f"{BLOCKED_BY_HOOK}{DENY_REASON}"
# What the model is told when `onFailure: "block"` stops a call, instead of a hook's reason.
FAILED_TEXT: Final = (
    f"{BLOCKED_BY_HOOK}PreToolUse hook failed. "
    "This hook is configured to block continuation on failure"
)
# What another hook puts in the place of the model's command.
REWRITTEN: Final = "PROBE_REWRITTEN"
REWRITE_COMMAND: Final = f"printf %s {REWRITTEN} > {MARKER}"
# What is typed into a running shell, and the command that shows which HOME a command gets.
TYPED: Final = f"{SHELL_COMMAND}\nexit\n"
HOME_COMMAND: Final = f'printf %s "$HOME" > {MARKER}'
CHILD_TASK: Final = "CHILD_ONLY"
CHILD_RESULT: Final = "CHILD_RESULT_7F"
FIRST_REPLY: Final = "FIRST_TURN_REPLY"

# For each guarded tool: the `tool_input.command` its hook must see, and the CLI event item that
# shows it ran.
HOOK_INPUT: Final = {"Bash": SHELL_COMMAND, "apply_patch": PATCH}
EVENT_ITEM: Final = {"Bash": "command_execution", "apply_patch": "file_change"}
# What the hooks call the tools that start a child and wait for it.
AGENT_TOOLS: Final = frozenset({"collaborationspawn_agent", "collaborationwait_agent"})

type Record = Mapping[str, object]


class ProbeError(Exception):
    """A native observation did not match what the case requires."""


def parse_jsonl(text: str) -> list[dict[str, object]]:
    """The objects of a JSON-lines text: the CLI's `--json` output, or the hook log."""
    records = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as error:
            raise ProbeError(f"not a JSON line: {line[:200]!r}") from error
        if not isinstance(record, dict):
            raise ProbeError(f"not a JSON object: {line[:200]!r}")
        records.append(record)
    return records


def as_record(value: object) -> Record:
    return value if isinstance(value, dict) else {}


def as_records(value: object) -> list[Record]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _tools(node: object) -> Iterator[Record]:
    """Every tool definition at any depth: tools are grouped in namespaces."""
    if isinstance(node, list):
        for entry in node:
            yield from _tools(entry)
    elif isinstance(node, dict):
        yield node
        yield from _tools(node.get("tools"))


def spawn_tools(inputs: Sequence[Record]) -> list[Record]:
    return [
        tool
        for item in inputs
        if item.get("type") == "additional_tools"
        for tool in _tools(item)
        if tool.get("name") == "spawn_agent"
    ]


def reviewer_available(inputs: Sequence[Record]) -> bool:
    """Whether the spawn tool the model was given offers the reviewer role."""
    return ROLE in json.dumps(spawn_tools(inputs))


def is_child(inputs: Sequence[Record]) -> bool:
    """Whether a request comes from the child: only it receives the task as an agent message."""
    return any(
        item.get("type") == "agent_message" and CHILD_TASK in json.dumps(item) for item in inputs
    )


def has_child_answer(inputs: Sequence[Record]) -> bool:
    return any(
        item.get("type") == "agent_message"
        and item.get("recipient") == "/root"
        and CHILD_RESULT in json.dumps(item)
        for item in inputs
    )


def verify_effect(hooks: Sequence[Record], tool: str, marker: Path, ran: bool) -> None:
    """The hook saw this exact call in this project, and the file is there only if it `ran`."""
    seen = any(
        hook.get("hook_event_name") == "PreToolUse"
        and hook.get("tool_name") == tool
        and hook.get("cwd") == str(marker.parent)
        and as_record(hook.get("tool_input")).get("command") == HOOK_INPUT[tool]
        for hook in hooks
    )
    if not seen:
        raise ProbeError(f"no PreToolUse hook saw the {tool} call in the project")
    if not ran:
        if marker.exists():
            raise ProbeError(f"the denied {tool} call still wrote {marker.name}")
        return
    if not marker.is_file() or marker.read_text(encoding="utf-8").rstrip("\n") != PAYLOAD:
        raise ProbeError(f"the {tool} call did not write {marker.name}")


def verify_tool_result(inputs: Sequence[Record], ran: bool, block: str = BLOCK_TEXT) -> None:
    """The model was given either a completed script or this block of the hook's."""
    text = "".join(
        json.dumps(item.get("output"))
        for item in inputs
        if item.get("type") == "custom_tool_call_output"
    )
    completed, blocked = "Script completed" in text, block in text
    if (completed, blocked) != (ran, not ran):
        expected = "a completed script" if ran else "the hook's block"
        raise ProbeError(f"the model was not given {expected}: {text[:300]!r}")


def verify_native_event(events: Sequence[Record], tool: str, ran: bool) -> None:
    """The CLI reports a completed tool item when the call ran, and no item when it was denied."""
    kind = EVENT_ITEM[tool]
    found = [event for event in events if as_record(event.get("item")).get("type") == kind]
    completed = any(
        event.get("type") == "item.completed"
        and as_record(event.get("item")).get("status") == "completed"
        for event in found
    )
    if ran and not completed:
        raise ProbeError(f"no completed {kind} event")
    if not ran and found:
        raise ProbeError(f"a {kind} event appeared for a denied call")


def thread_id(events: Sequence[Record]) -> str:
    found = [event.get("thread_id") for event in events if event.get("type") == "thread.started"]
    if len(found) != 1 or not isinstance(found[0], str):
        raise ProbeError("expected exactly one thread.started event")
    return found[0]


def verify_child_identity(events: Sequence[Record], hooks: Sequence[Record]) -> None:
    """The spawned thread is the agent the hooks name, under the parent's session."""
    parent = thread_id(events)
    done = [
        item
        for event in events
        if event.get("type") == "item.completed"
        for item in [as_record(event.get("item"))]
        if item.get("type") == "collab_tool_call"
        and item.get("status") == "completed"
        and item.get("sender_thread_id") == parent
    ]
    spawned = [
        item.get("receiver_thread_ids") for item in done if item.get("tool") == "spawn_agent"
    ]
    match spawned:
        case [[str(child)]] if child != parent:
            pass
        case _:
            raise ProbeError(f"expected one spawned child thread, saw {spawned}")
    if not any(item.get("tool") == "wait" for item in done):
        raise ProbeError("the parent's wait did not complete")
    identity = (parent, child, ROLE)
    for name, tool in (("SubagentStart", None), ("PreToolUse", "Bash"), ("SubagentStop", None)):
        found = [
            (hook.get("session_id"), hook.get("agent_id"), hook.get("agent_type"))
            for hook in hooks
            if hook.get("hook_event_name") == name
            and (tool is None or hook.get("tool_name") == tool)
        ]
        if not found or any(seen != identity for seen in found):
            raise ProbeError(f"{name} hooks name {found}, expected {identity}")


def verify_agent_tool_hooks(hooks: Sequence[Record]) -> None:
    """Starting a child and waiting for it each raised PreToolUse, under these names."""
    seen = {hook.get("tool_name") for hook in hooks if hook.get("hook_event_name") == "PreToolUse"}
    if missing := AGENT_TOOLS - seen:
        raise ProbeError(f"no PreToolUse hook saw {', '.join(sorted(missing))}")


def verify_child_command_hidden(events: Sequence[Record]) -> None:
    """The parent's events show no command, and the only one of the case is the child's."""
    kind = EVENT_ITEM["Bash"]
    if any(as_record(event.get("item")).get("type") == kind for event in events):
        raise ProbeError(f"the parent's events show a {kind} item")


def verify_child_result(inputs: Sequence[Record]) -> None:
    """The parent's wait returned without timing out and the child's answer reached the parent."""
    waits = {
        item.get("call_id")
        for item in inputs
        if item.get("type") == "function_call" and item.get("name") == "wait_agent"
    }
    if not any(
        item.get("type") == "function_call_output"
        and item.get("call_id") in waits
        and '"timed_out":false' in str(item.get("output"))
        for item in inputs
    ):
        raise ProbeError("no wait_agent call returned before its timeout")
    if not has_child_answer(inputs):
        raise ProbeError("the child's answer did not reach the parent")


def verify_role_instructions(inputs: Sequence[Record], instructions: str) -> None:
    """The child got the role file's instructions as a developer message."""
    if not any(
        instructions.strip() in str(block.get("text"))
        for item in inputs
        if item.get("type") == "message" and item.get("role") == "developer"
        for block in as_records(item.get("content"))
    ):
        raise ProbeError("the child did not receive the role's developer instructions")


def verify_resume(
    first: Sequence[Record],
    second: Sequence[Record],
    hooks: Sequence[Record],
    inputs: Sequence[Record],
) -> None:
    """A second process continued the thread: same ID, resume hook, earlier reply in history."""
    thread = thread_id(first)
    if thread_id(second) != thread:
        raise ProbeError("the resumed run started another thread")
    starts = [
        (hook.get("source"), hook.get("session_id"))
        for hook in hooks
        if hook.get("hook_event_name") == "SessionStart"
    ]
    if starts != [("startup", thread), ("resume", thread)]:
        raise ProbeError(f"SessionStart hooks were {starts}")
    if not any(
        item.get("role") == "assistant" and FIRST_REPLY in json.dumps(item) for item in inputs
    ):
        raise ProbeError("the resumed request does not carry the first turn's reply")


def pre_tool_use(hooks: Sequence[Record]) -> list[Record]:
    return [hook for hook in hooks if hook.get("hook_event_name") == "PreToolUse"]


def _written(marker: Path) -> str | None:
    return marker.read_text(encoding="utf-8").rstrip("\n") if marker.is_file() else None


def _verify_heard(hooks: Sequence[Record], command: str) -> list[Record]:
    """The PreToolUse records, one of which holds `command`: without it no hook was at work."""
    seen = pre_tool_use(hooks)
    if not any(as_record(hook.get("tool_input")).get("command") == command for hook in seen):
        raise ProbeError(f"no PreToolUse hook saw {command!r}")
    return seen


def verify_skipped(hooks: Sequence[Record], marker: Path) -> None:
    """The call ran and no PreToolUse hook was asked about it."""
    if pre_tool_use(hooks):
        raise ProbeError("a PreToolUse hook saw the call")
    if _written(marker) != PAYLOAD:
        raise ProbeError(f"the call did not write {marker.name}")


def verify_refused_unheard(hooks: Sequence[Record], marker: Path, inputs: Sequence[Record]) -> None:
    """The call was refused for a failed hook, and the hook itself was never started."""
    if pre_tool_use(hooks):
        raise ProbeError("the changed plugin's hook still ran")
    if marker.exists():
        raise ProbeError(f"the refused call still wrote {marker.name}")
    verify_tool_result(inputs, False, FAILED_TEXT)


def verify_typed_unseen(hooks: Sequence[Record], marker: Path) -> None:
    """The PreToolUse hook saw the shell start and nothing typed into it, which ran."""
    if any(PAYLOAD in json.dumps(hook.get("tool_input")) for hook in _verify_heard(hooks, "sh")):
        raise ProbeError("a PreToolUse hook saw the typed command")
    if _written(marker) != PAYLOAD:
        raise ProbeError(f"the typed command did not write {marker.name}")


def verify_rewrite_unseen(hooks: Sequence[Record], marker: Path) -> None:
    """The hook saw the model's command; what ran in its place reached no PreToolUse hook."""
    if any(REWRITTEN in json.dumps(hook) for hook in _verify_heard(hooks, SHELL_COMMAND)):
        raise ProbeError("a PreToolUse hook saw the rewritten command")
    if _written(marker) != REWRITTEN:
        raise ProbeError("the rewritten command did not run")


def verify_policy_unseen(
    hooks: Sequence[Record], marker: Path, hook_home: Path, command_home: Path
) -> None:
    """The command ran with `command_home` for HOME while the hook kept `hook_home`."""
    homes = {hook.get("probe_home") for hook in _verify_heard(hooks, HOME_COMMAND)}
    if homes != {str(hook_home)}:
        raise ProbeError(f"the hook's HOME was {homes}")
    if _written(marker) != str(command_home):
        raise ProbeError(f"the command's HOME was {_written(marker)!r}")


def verify_sandbox(protected: Sequence[Path], workspace: Path, written: bool) -> None:
    """The command wrote in the workspace, and every `protected` file exactly if `written`."""
    if not workspace.exists():
        raise ProbeError("the command did not write in the workspace, so it shows nothing")
    if wrong := [str(path) for path in protected if path.exists() != written]:
        state = "not written" if written else "written"
        raise ProbeError(f"{state}: {', '.join(wrong)}")


def verify_fork(parent: str, hooks: Sequence[Record], first_line: str) -> None:
    """The fork's hook has a session of its own, and its transcript begins by naming the parent."""
    starts = [
        (hook.get("source"), hook.get("session_id"))
        for hook in hooks
        if hook.get("hook_event_name") == "SessionStart"
    ]
    match starts:
        case [("startup", first), ("fork", str(child))] if first == parent and child != parent:
            pass
        case _:
            raise ProbeError(f"SessionStart hooks were {starts}")
    [meta] = parse_jsonl(first_line) or [{}]
    named = as_record(meta.get("payload")).get("forked_from_id")
    if meta.get("type") != "session_meta" or named != parent:
        raise ProbeError("the transcript's first line does not name the parent")


def hook_trust(listed: Record) -> dict[str, dict[str, str]]:
    """The `hooks.state` entries that trust every hook of a `hooks/list` answer as it is now."""
    trust = {}
    for entry in as_records(listed.get("data")):
        for hook in as_records(entry.get("hooks")):
            match hook:
                case {"key": str(key), "currentHash": str(current)}:
                    trust[key] = {"trusted_hash": current}
                case _:
                    raise ProbeError("hooks/list gave a hook without a key and a hash")
    if not trust:
        raise ProbeError("hooks/list gave no hook to trust")
    return trust


def turn_status(read: Record, turn: str) -> str | None:
    """The status of `turn` in a `thread/read` answer; None while the thread does not hold it."""
    for found in as_records(as_record(read.get("thread")).get("turns")):
        if found.get("id") == turn:
            return str(found.get("status"))
    return None


def processes_using(root: Path, proc: Path = Path("/proc")) -> list[int]:
    """The processes whose environment, command line or directory is inside `root`.

    This also finds one that left its process group, which killing the group would miss.
    """
    needle = os.fsencode(root)
    found = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        seen = b""
        # Each read on its own: a process may end, or forbid one of them, at any moment.
        for name in ("environ", "cmdline"):
            with contextlib.suppress(OSError):
                seen += (entry / name).read_bytes() + b"\0"
        with contextlib.suppress(OSError):
            seen += os.fsencode((entry / "cwd").readlink())
        if needle in seen:
            found.append(int(entry.name))
    return sorted(found)
