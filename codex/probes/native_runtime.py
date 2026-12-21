"""Offline probe of the installed Codex CLI: hooks, tool denial, custom roles, child agents, resume.

The real `codex exec` runs against a scripted Responses provider on loopback, with a fresh scratch
home, project and config for every case. No login, no quota, no user settings. The script of each
case makes the model call a native tool; the verdict comes from native effects (files, hook
payloads, CLI events, what the model was given back), never from what the model says.

Run it with `uv run python codex/probes/native_runtime.py`.
"""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Final, Literal

# The sibling modules, also when this file is loaded by its path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from native_checks import (
    CHILD_RESULT,
    DENY_REASON,
    FIRST_REPLY,
    MARKER,
    PAYLOAD,
    ROLE,
    SHELL_COMMAND,
    ProbeError,
    Record,
    is_child,
    parse_jsonl,
    processes_using,
    reviewer_available,
    spawn_tools,
    thread_id,
    verify_agent_tool_hooks,
    verify_child_command_hidden,
    verify_child_identity,
    verify_child_result,
    verify_effect,
    verify_native_event,
    verify_resume,
    verify_role_instructions,
    verify_tool_result,
)
from native_provider import (
    CALL_SOURCE,
    MODEL,
    Provider,
    Script,
    custom_call,
    function_call,
    message,
    reply_script,
    response_packets,
    serving,
    spawn_script,
    tool_script,
)

from coven.proc import run_reaped

# The names the tests of the probe use.
__all__ = [
    "CHILD_RESULT",
    "DENY_REASON",
    "FIRST_REPLY",
    "PAYLOAD",
    "SHELL_COMMAND",
    "ProbeError",
    "Scratch",
    "config_toml",
    "custom_call",
    "function_call",
    "is_child",
    "message",
    "parse_jsonl",
    "processes_using",
    "response_packets",
    "reviewer_available",
    "scratch_environment",
    "spawn_script",
    "tool_script",
    "verify_agent_tool_hooks",
    "verify_child_command_hidden",
    "verify_child_identity",
    "verify_child_result",
    "verify_effect",
    "verify_native_event",
    "verify_resume",
    "verify_role_instructions",
    "verify_tool_result",
]

ROLES: Final = Path(__file__).resolve().parents[1] / "content" / "agents"
RUN_SECONDS: Final = 60.0
SETTLE_SECONDS: Final = 1.0
# A process can start another between a scan and its kill: look again, a bounded number of times.
KILL_ROUNDS: Final = 20
KILL_PAUSE: Final = 0.05
# The signals that end the probe, held while it cleans up.
HELD_SIGNALS: Final = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
# The hook trust bypass is for the scratch config alone, whose only hook the probe just wrote.
EXEC_FLAGS: Final = (
    "--json",
    "--strict-config",
    "--skip-git-repo-check",
    "--dangerously-bypass-hook-trust",
)

type HookMode = Literal["allow", "stderr", "json", "silent"]

# Logs every event, then answers a PreToolUse call of a guarded tool as its mode says. The spawn
# and wait tools also raise PreToolUse, so they must pass or no child would ever start.
HOOK_SOURCE: Final = """\
import json
import sys

mode, log, reason = sys.argv[1:4]
event = json.load(sys.stdin)
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(event) + "\\n")
if event["hook_event_name"] != "PreToolUse" or event["tool_name"] not in ("Bash", "apply_patch"):
    sys.exit(0)
if mode == "stderr":
    print(reason, file=sys.stderr)
if mode in ("stderr", "silent"):
    sys.exit(2)
if mode == "json":
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason,
    }}))
"""


@dataclass(frozen=True, slots=True)
class Scratch:
    root: Path

    @property
    def codex_home(self) -> Path:
        return self.root / "codex"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def marker(self) -> Path:
        return self.work / MARKER

    @property
    def hooks_log(self) -> Path:
        return self.root / "hooks.jsonl"

    def make(self) -> None:
        for directory in (self.codex_home, self.home, self.work, self.tmp):
            directory.mkdir()

    def hooks(self) -> list[dict[str, object]]:
        if not self.hooks_log.exists():
            return []
        return parse_jsonl(self.hooks_log.read_text(encoding="utf-8"))


def scratch_environment(scratch: Scratch, proxy: str, search_path: str) -> dict[str, str]:
    """The whole environment of the CLI: nothing is inherited from the caller."""
    proxies = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
    return {
        "PATH": search_path,
        "HOME": str(scratch.home),
        "CODEX_HOME": str(scratch.codex_home),
        # Codex installs no helper aliases when its home is under the temporary directory, so this
        # one is next to CODEX_HOME, not above it.
        "TMPDIR": str(scratch.tmp),
        "LANG": "C.UTF-8",
        "COVEN_FAKE_KEY": "fake-local-only",
        **dict.fromkeys(proxies, proxy),
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
    }


def config_toml(provider_url: str) -> str:
    """Only the scripted provider, and nothing that makes the CLI call out or stay running."""
    return f"""\
model = "{MODEL}"
model_provider = "fake"
approval_policy = "never"
sandbox_mode = "workspace-write"
web_search = "disabled"
check_for_update_on_startup = false

[analytics]
enabled = false

[feedback]
enabled = false

[otel]
metrics_exporter = "none"

[features]
apps = false
plugins = false
remote_plugin = false
daemon_auto_start = false
daemon_updates = false
shell_snapshot = false

[model_providers.fake]
name = "Fake"
base_url = "{provider_url}/v1"
wire_api = "responses"
env_key = "COVEN_FAKE_KEY"
requires_openai_auth = false
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
"""


def prepare(scratch: Scratch, provider_url: str, hook_mode: HookMode, roles: bool) -> None:
    scratch.make()
    if roles:
        shutil.copytree(ROLES, scratch.codex_home / "agents")
    (scratch.codex_home / "config.toml").write_text(config_toml(provider_url), encoding="utf-8")
    hook = scratch.root / "hook.py"
    hook.write_text(HOOK_SOURCE, encoding="utf-8")
    argv = [sys.executable, "-I", str(hook), hook_mode, str(scratch.hooks_log), DENY_REASON]
    handlers = [{"matcher": "", "hooks": [{"type": "command", "command": shlex.join(argv)}]}]
    events = ("SessionStart", "SubagentStart", "SubagentStop", "PreToolUse")
    hooks = {"hooks": dict.fromkeys(events, handlers)}
    (scratch.codex_home / "hooks.json").write_text(json.dumps(hooks), encoding="utf-8")


def installed(program: str) -> str:
    found = shutil.which(program)
    if found is None:
        raise ProbeError(f"{program} is not on PATH")
    return found


def search_path() -> str:
    """Where `codex` and the `node` that starts it are, then the system's own programs."""
    folders = [str(Path(installed(name)).parent) for name in ("codex", "node")]
    return os.pathsep.join(dict.fromkeys([*folders, "/usr/bin", "/bin"]))


@dataclass(frozen=True, slots=True)
class Leftovers:
    """What still used a scratch root after a run: what was killed, and what would not die."""

    killed: Mapping[int, str]
    running: list[int]

    def __bool__(self) -> bool:
        return bool(self.killed or self.running)

    def __str__(self) -> str:
        named = ", ".join(f"{pid} {line}".strip() for pid, line in self.killed.items())
        text = f"{len(self.killed)} process(es) outlived codex and were sent KILL: {named}"
        if self.running:
            text += f"; still running: {', '.join(map(str, self.running))}"
        return text


def command_line(pid: int) -> str:
    """What `pid` runs, for a report; empty when it is gone or not ours to read."""
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\0", b" ").decode(errors="replace").strip()


@contextlib.contextmanager
def signals_held() -> Iterator[None]:
    """Run the whole block, then let the signal that came meanwhile end the probe as it would have.

    Start no process inside: it would inherit the blocked signals.
    """
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    try:
        # Raises for a signal that came just before, with the signals already blocked.
        signal.pthread_sigmask(signal.SIG_BLOCK, HELD_SIGNALS)
    finally:
        # So the block runs in that case too, and the error goes on afterwards.
        try:
            yield
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous)


@signals_held()
def end_processes(root: Path) -> Leftovers:
    """Kill what still uses `root` after a moment to settle, until a scan finds nothing."""
    killed: dict[int, str] = {}
    deadline = time.monotonic() + SETTLE_SECONDS
    try:
        while time.monotonic() < deadline and processes_using(root):
            time.sleep(0.05)
    finally:
        # Whatever ended the wait must not skip the killing.
        left = processes_using(root)
        for _ in range(KILL_ROUNDS):
            if not left:
                break
            for pid in left:
                killed.setdefault(pid, command_line(pid))
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            time.sleep(KILL_PAUSE)
            left = processes_using(root)
        leftovers = Leftovers(killed, left)
        # Printed here, so it is said also when a signal or a timeout ends the run.
        if leftovers:
            print(f"NOTE {_without_home(str(leftovers))}")
    return leftovers


def run_scratch(
    argv: Sequence[str], scratch: Scratch, env: Mapping[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run to the end or the timeout; a process that outlives the run fails it."""
    try:
        done = run_reaped(argv, timeout=RUN_SECONDS, cwd=scratch.work, env=env)
    finally:
        # Only clean up here: a raise would replace the timeout or the interrupt in flight.
        left = end_processes(scratch.root)
    if left:
        raise ProbeError(str(left))
    if done.returncode != 0:
        raise ProbeError(f"codex exited {done.returncode}: {done.stderr[-1000:]}")
    return done


@dataclass(frozen=True, slots=True)
class Session:
    scratch: Scratch
    provider: Provider
    env: Mapping[str, str]

    def codex(self, *args: str) -> list[dict[str, object]]:
        """One `codex exec` process; its JSON events."""
        argv = [installed("codex"), "exec", *args]
        return parse_jsonl(run_scratch(argv, self.scratch, self.env).stdout)

    def first_turn(self, prompt: str) -> list[dict[str, object]]:
        return self.codex(
            *EXEC_FLAGS, "--sandbox", "workspace-write", "-C", str(self.scratch.work), prompt
        )

    def resume(self, thread: str, prompt: str) -> list[dict[str, object]]:
        return self.codex("resume", *EXEC_FLAGS, thread, prompt)


@contextlib.contextmanager
def scratch_folder() -> Iterator[Path]:
    """A new folder; on the way out nothing uses it any more, and it is gone, or the case fails."""
    with signals_held():
        # A signal between its creation and its finalizer would leave it.
        folder = tempfile.TemporaryDirectory(
            prefix="coven-codex-probe-", ignore_cleanup_errors=True
        )
    root = Path(folder.name).resolve()
    try:
        yield root
    finally:
        with signals_held():
            # Again, for a signal that came between the end of a run and its own cleanup.
            left = end_processes(root)
            # A folder that stays is reported below: an error here would replace a signal in flight.
            with contextlib.suppress(OSError):
                folder.cleanup()
            kept = f"could not remove {root}" if root.exists() else ""
            if kept:
                print(f"NOTE {_without_home(kept)}")
    if problem := str(left) if left else kept:
        raise ProbeError(problem)


@contextlib.contextmanager
def scratch_session(
    script: Script, hook_mode: HookMode = "allow", *, roles: bool = False
) -> Iterator[Session]:
    """A fresh scratch root and provider, both gone on the way out."""
    with scratch_folder() as root:
        scratch = Scratch(root)
        with serving(script) as provider:
            prepare(scratch, provider.url, hook_mode, roles)
            env = scratch_environment(scratch, provider.url, search_path())
            try:
                yield Session(scratch, provider, env)
            finally:
                # Printed here so that an error in flight does not hide it.
                for target in provider.refused:
                    print(f"NOTE refused an outbound request: {target}")
        # The provider has stopped, so every request it got is in the list.
        if provider.refused:
            raise ProbeError(f"tried to leave the machine: {', '.join(provider.refused)}")


def codex_version() -> str:
    with scratch_session(reply_script("unused")) as session:
        argv = [installed("codex"), "--version"]
        return run_scratch(argv, session.scratch, session.env).stdout.strip()


# -- the cases ------------------------------------------------------------------------------------


def _last_request(requests: Sequence[list[Record]]) -> list[Record]:
    if not requests:
        raise ProbeError("the CLI sent the provider no request")
    return requests[-1]


def tool_case(tool: str, hook_mode: HookMode) -> None:
    ran = hook_mode in ("allow", "silent")
    with scratch_session(tool_script(CALL_SOURCE[tool]), hook_mode) as session:
        events = session.first_turn("Run the probe call.")
        verify_effect(session.scratch.hooks(), tool, session.scratch.marker, ran)
        verify_tool_result(_last_request(session.provider.requests), ran)
        verify_native_event(events, tool, ran)


def role_control_case() -> None:
    """Without role files the spawn tool is there and does not offer the reviewer."""
    with scratch_session(reply_script("DONE")) as session:
        session.first_turn("Reply DONE.")
        inputs = _last_request(session.provider.requests)
        if not spawn_tools(inputs):
            raise ProbeError("no spawn_agent tool, so this control shows nothing")
        if reviewer_available(inputs):
            raise ProbeError(f"{ROLE} is offered without its role file")


def child_case(hook_mode: HookMode) -> None:
    ran = hook_mode == "allow"
    role = tomllib.loads((ROLES / f"{ROLE}.toml").read_text(encoding="utf-8"))
    with scratch_session(spawn_script(), hook_mode, roles=True) as session:
        events = session.first_turn("Have the reviewer subagent check, wait, then report.")
        requests = session.provider.requests
        parent = [inputs for inputs in requests if not is_child(inputs)]
        child = [inputs for inputs in requests if is_child(inputs)]
        if not parent or not reviewer_available(parent[0]):
            raise ProbeError(f"the spawn tool does not offer {ROLE}")
        verify_role_instructions(_last_request(child), str(role["developer_instructions"]))
        hooks = session.scratch.hooks()
        verify_child_identity(events, hooks)
        verify_agent_tool_hooks(hooks)
        verify_child_command_hidden(events)
        by_child = [hook for hook in hooks if hook.get("agent_id")]
        verify_effect(by_child, "Bash", session.scratch.marker, ran)
        verify_tool_result(_last_request(child), ran)
        verify_child_result(_last_request(parent))


def resume_case() -> None:
    with scratch_session(reply_script(FIRST_REPLY)) as session:
        first = session.first_turn("First turn.")
        second = session.resume(thread_id(first), "Second turn.")
        inputs = _last_request(session.provider.requests)
        verify_resume(first, second, session.scratch.hooks(), inputs)


# What a PASS of each case means.
CASES: Final[tuple[tuple[str, Callable[[], None], str], ...]] = (
    ("bash-allow", partial(tool_case, "Bash", "allow"), "hook saw the call, command ran"),
    ("bash-deny-stderr", partial(tool_case, "Bash", "stderr"), "exit 2 with stderr blocked it"),
    ("bash-deny-json", partial(tool_case, "Bash", "json"), "JSON deny blocked it"),
    (
        "bash-exit2-silent",
        partial(tool_case, "Bash", "silent"),
        "NOT BLOCKED: exit 2 with empty stderr let the command run",
    ),
    ("patch-allow", partial(tool_case, "apply_patch", "allow"), "hook saw the patch, file added"),
    (
        "patch-deny-stderr",
        partial(tool_case, "apply_patch", "stderr"),
        "exit 2 with stderr blocked it",
    ),
    ("patch-deny-json", partial(tool_case, "apply_patch", "json"), "JSON deny blocked it"),
    (
        "patch-exit2-silent",
        partial(tool_case, "apply_patch", "silent"),
        "NOT BLOCKED: exit 2 with empty stderr let the patch apply",
    ),
    ("role-absent", role_control_case, f"without role files, spawn does not offer {ROLE}"),
    (
        "child-allow",
        partial(child_case, "allow"),
        "role offered and applied, IDs match, command ran, answer reached the parent",
    ),
    (
        "child-deny",
        partial(child_case, "stderr"),
        "role offered and applied, IDs match, child command blocked",
    ),
    ("cold-resume", resume_case, "new process, same thread ID, SessionStart source=resume"),
)


def _without_home(text: str) -> str:
    return text.replace(str(Path.home()), "~")


@contextlib.contextmanager
def exit_on_termination() -> Iterator[None]:
    """While inside, a TERM or HUP unwinds the probe, so what it started is killed and removed.

    `run_reaped` kills the codex group and then calls the handler set here. A second TERM or HUP is
    ignored, and `signals_held` keeps a first one, or a Ctrl-C, from cutting the cleanup short. A
    signal that was already ignored stays ignored.
    """
    stopping = False

    def stop(signum: int, _frame: object) -> None:
        nonlocal stopping
        if not stopping:
            stopping = True
            raise SystemExit(128 + signum)

    ours = [
        signum
        for signum in (signal.SIGTERM, signal.SIGHUP)
        if signal.getsignal(signum) != signal.SIG_IGN
    ]
    previous = {signum: signal.signal(signum, stop) for signum in ours}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)


def main() -> int:
    with exit_on_termination():
        return run_cases()


def run_cases() -> int:
    try:
        print(codex_version())
    except (ProbeError, subprocess.SubprocessError, OSError) as error:
        print(f"FAIL setup: {_without_home(str(error))}")
        return 1
    failed = 0
    for name, case, meaning in CASES:
        try:
            case()
        except subprocess.TimeoutExpired:
            failed += 1
            print(f"FAIL {name}: codex did not finish in {RUN_SECONDS:g} s")
        except (ProbeError, OSError) as error:
            failed += 1
            print(f"FAIL {name}: {_without_home(str(error))}")
        else:
            print(f"PASS {name}: {meaning}")
    print(f"{len(CASES) - failed}/{len(CASES)} cases passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
