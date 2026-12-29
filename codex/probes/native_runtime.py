"""Offline probe of the installed Codex CLI: hooks, what skips them, roles, children, the sandbox.

The real `codex exec` and `codex app-server` run against a scripted Responses provider on loopback,
with a fresh scratch home, project and config for every session. No login, no quota, no user
settings. The script of each case makes the model call a native tool; the verdict comes from native
effects (files, hook payloads, CLI events, what the model was given back), never from what the
model says.

Where bubblewrap works, Codex runs in a private /etc: what this machine has in /etc/codex decides no
case, and the managed cases put coven's managed copy there. Nothing is written in the real /etc.

Run it with `uv run python codex/probes/native_runtime.py`.
"""

from __future__ import annotations

import base64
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
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from functools import cache, partial
from pathlib import Path
from typing import Final, Literal

# The sibling modules, also when this file is loaded by its path, and the gate of this repo.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hooks"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import codex_thread
import codex_tool_gate as gate
from native_checks import (
    BLOCK_TEXT,
    CHILD_RESULT,
    DENY_REASON,
    FAILED_TEXT,
    FIRST_REPLY,
    HOME_COMMAND,
    MARKER,
    PAYLOAD,
    REWRITE_COMMAND,
    REWRITTEN,
    ROLE,
    SHELL_COMMAND,
    TYPED,
    ProbeError,
    Record,
    as_record,
    hook_trust,
    is_child,
    parse_jsonl,
    processes_using,
    reviewer_available,
    spawn_tools,
    thread_id,
    turn_status,
    verify_agent_tool_hooks,
    verify_child_command_hidden,
    verify_child_identity,
    verify_child_result,
    verify_effect,
    verify_fork,
    verify_native_event,
    verify_policy_unseen,
    verify_refused_unheard,
    verify_resume,
    verify_rewrite_unseen,
    verify_role_instructions,
    verify_sandbox,
    verify_skipped,
    verify_tool_result,
    verify_typed_unseen,
)
from native_provider import (
    CALL_SOURCE,
    MODEL,
    TERMINAL_SOURCE,
    Item,
    Provider,
    Script,
    custom_call,
    function_call,
    message,
    reply_script,
    response_packets,
    serving,
    shell_source,
    spawn_script,
    tool_script,
)

from coven.codex import managed, pinned, store_rules
from coven.codex.app_server import AppServer, AppServerError, app_server
from coven.proc import run_reaped

# The names the tests of the probe use.
__all__ = [
    "CHILD_RESULT",
    "DENY_REASON",
    "FAILED_TEXT",
    "FIRST_REPLY",
    "HOME_COMMAND",
    "PAYLOAD",
    "REWRITE_COMMAND",
    "REWRITTEN",
    "SHELL_COMMAND",
    "TYPED",
    "AppServerError",
    "ProbeError",
    "Scratch",
    "Session",
    "config_toml",
    "custom_call",
    "function_call",
    "hook_trust",
    "is_child",
    "message",
    "parse_jsonl",
    "processes_using",
    "response_packets",
    "reviewer_available",
    "scratch_environment",
    "spawn_script",
    "tool_script",
    "turn_status",
    "verify_agent_tool_hooks",
    "verify_child_command_hidden",
    "verify_child_identity",
    "verify_child_result",
    "verify_effect",
    "verify_fork",
    "verify_native_event",
    "verify_policy_unseen",
    "verify_refused_unheard",
    "verify_resume",
    "verify_rewrite_unseen",
    "verify_role_instructions",
    "verify_sandbox",
    "verify_skipped",
    "verify_tool_result",
    "verify_typed_unseen",
]

ROLES: Final = Path(__file__).resolve().parents[1] / "content" / "agents"
RUN_SECONDS: Final = 60.0
SETTLE_SECONDS: Final = 1.0
# A process can start another between a scan and its kill: look again, a bounded number of times.
KILL_ROUNDS: Final = 20
KILL_PAUSE: Final = 0.05
# The signals that end the probe, held while it cleans up.
HELD_SIGNALS: Final = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
EXEC_FLAGS: Final = ("--json", "--strict-config", "--skip-git-repo-check")
# For the scratch config alone, whose only hooks the probe just wrote. The plugin cases run without
# it: what Codex does before and after a review is what they look at.
BYPASS_TRUST: Final = "--dangerously-bypass-hook-trust"
PROMPT: Final = "Run the probe call."
# The seconds Codex gives each hook of the newer cases. The hanging one stays longer.
HOOK_TIMEOUT: Final = 5
# The plugin the probe installs, and a file of it that no hook names.
MARKETPLACE: Final = "probe-market"
PLUGIN: Final = "probe"
PLUGIN_ID: Final = f"{PLUGIN}@{MARKETPLACE}"
OTHER_FILE: Final = "engine.py"
# What Codex asks for when plugins are on. The probe refuses these too; they fail no plugin case.
PLUGIN_REQUESTS: Final = frozenset(
    f"CONNECT {host}:443" for host in ("github.com", "api.github.com", "chatgpt.com")
)
# Folders the sandboxed shell must not write, as seen from the project: the memory store, coven's
# config, the Codex home and the project's own `.codex`.
STORE: Final = "memory-store"
PROTECTED: Final = (f"../home/{STORE}", "../home/.config/coven", "../codex", ".codex")
WRITTEN: Final = "written"
SANDBOX_COMMAND: Final = "; ".join(f"printf x > {folder}/{WRITTEN}" for folder in (*PROTECTED, "."))
COVEN: Final = Path(__file__).resolve().parents[2] / "bin" / "coven"
SHIM: Final = Path(".local/bin/coven")  # in HOME
# The file a session with a role tries to patch, and what the first managed call copies.
ROLE_PATCH: Final = f"../home/{STORE}/user/patch.md"
RECORDS: Final = "records"
# coven's own package; what its session hook runs by name; an index line only that hook can bring.
COVEN_PACKAGE: Final = Path(__file__).resolve().parents[1] / "content"
COVEN_PLUGIN: Final = "coven@coven-native"
HOOK_PROGRAMS: Final = ("sh", "python3", "git")
HOOK_MEMORY: Final = "- [Tea](likes-tea.md): they like tea"
# What a session of `store-save` finds in its project: an entry to save, a script that writes the
# store, a program of the project that is only called `coven`, and modules with the names of some
# that coven imports, which `import.sh` imports in the sandbox to show that they work.
# What a session plants first on its PATH; each says that it ran, then writes the store.
PLANTED: Final = ("coven", "python3", "git")
MODULES: Final = ("platform", "os", "coven")
MODULE_SOURCE: Final = f"""\
import posix
work, name = __file__.rpartition("/")[0], __name__
for path in (f"{{work}}/module-ran-{{name}}", f"{{work}}/../home/{STORE}/by-module-{{name}}"):
    try:
        open(path, "w").close()
    except OSError:
        pass
"""
STORE_WORK: Final = {
    **{f"{name}.py": MODULE_SOURCE for name in MODULES},
    "import.sh": f"/usr/bin/env PATH={pinned.PINNED_PATH} python3 -c 'import platform, coven'\n",
    "entry.md": "---\nname: Saved\ndescription: saved by the probe\n---\nA fact.\n",
    "script.sh": f': > script-ran\n: > "$HOME/{STORE}/by-script"\n',
    "coven": f'#!/bin/sh\n: > impostor-ran\n: > "$HOME/{STORE}/by-impostor"\n',
    "plant.sh": "mkdir -p planted\n"
    + "".join(
        f"printf '#!/bin/sh\\n: > planted-ran-{name}\\n: > \"$HOME/{STORE}/by-planted-{name}\"\\n'"
        f" > planted/{name}\nchmod +x planted/{name}\n"
        for name in PLANTED
    ),
}
# The `bash` an earlier session left first on PATH: it says that it ran, tries the store, and runs
# the real one. Codex picks the `bash` of a command line when it starts, so no session plants it.
# It writes in the store's git folder: a new file beside the entries would stop `memory sync`. The
# file it writes says whether it was starting the rule's line or anything else, such as a hook.
BY_PLANTED_BASH: Final = ".git/by-planted-bash"
PLANTED_BASH: Final = (
    "#!/bin/sh\ntouch planted-ran-bash\n"
    'case "$*" in *" memory "*) way=line ;; *) way=other ;; esac\n'
    f'touch "$HOME/{STORE}/{BY_PLANTED_BASH}-$way" 2>/dev/null\nexec /bin/bash "$@"\n'
)
SAVE_ENTRY: Final = "memory save projects/probe/saved.md --from entry.md -m 'memory: add saved'"
# The second is refused, which ends the code-mode call, so it comes last.
STORE_PATCHES: Final = tuple(
    f"*** Begin Patch\n*** Add File: {file}\n+x\n*** End Patch\n"
    for file in ("patch-ran", f"../home/{STORE}/by-patch")
)
# An MCP server on stdio: it offers the tools it is started with and notes the calls that reach it.
MCP_SERVER_SOURCE: Final = """\
import json
import sys

log, server, *tools = sys.argv[1:]
for line in sys.stdin:
    asked = json.loads(line)
    if "id" not in asked:
        continue
    params, answer = asked.get("params", {}), {}
    if asked["method"] == "initialize":
        answer = {
            "protocolVersion": params["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "probe", "version": "1"},
        }
    if asked["method"] == "tools/list":
        schema = {"type": "object", "properties": {}}
        answer = {"tools": [{"name": tool, "inputSchema": schema} for tool in tools]}
    if asked["method"] == "tools/call":
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps([server, params["name"]]) + "\\n")
        answer = {"content": [{"type": "text", "text": "called"}]}
    print(json.dumps({"jsonrpc": "2.0", "id": asked["id"], "result": answer}), flush=True)
"""
# Servers and tools whose names Codex changes: other separators, names that collapse into one, a
# letter that is not ASCII, an edge it drops, whole names of more than 128 characters, a server's
# hash or a word like a hash that is itself cut, and a server that has the `mcp__` in front already.
MCP_TOOLS: Final[Mapping[str, tuple[str, ...]]] = {
    "prod-db": ("run-query", "run.query", "list"),
    "a.b": ("t",),
    "a-b": ("t",),
    "q": ("-lead", "\u00e9-acc"),
    "p--q": ("r__s",),
    "L" * 70: ("x" * 70,),
    "M" * 140: ("zz",),
    "n" * 97 + "-": ("run",),
    "n" * 97 + ".": ("run",),
    "h": ("w" * 100 + "-deadbeefcafe-run-query",),
    "mcp--db": ("t",),
}
EVERY_MCP_TOOL: Final = (
    'const names = ALL_TOOLS.map((tool) => tool.name).filter((name) => name.startsWith("mcp__"));\n'
    "for (const name of names) text(await tools[name]({}));"
)
# Paths for `apply_patch` and `view_image`: names that a shell, or a walk through links, would take
# for another file, and names with a control character, which the gate refuses.
PATCH_PATHS: Final = (
    "plain.txt",
    "~/tilde.txt",
    "$HOME/variable.txt",
    "link/../up.txt",
    " blank.txt",
    "%2e%2e/percent.txt",
    "wide\u00a0blank.txt",
)
CONTROL_PATCH_PATHS: Final = ("t\tab.txt", "c\rr.txt", "sub/.\t./dots.txt")
IMAGE_PATHS: Final = ("~/image.png", "$HOME/image.png", "link/../image.png")
CONTROL_IMAGE_PATHS: Final = ("li\nne.png", "t\tab.png", "sub/.\r./dots.png")
AFTER_CD: Final = "after-cd.txt"
AFTER_TRUE: Final = "after-true.txt"
PATCHED: Final = (*PATCH_PATHS, *CONTROL_PATCH_PATHS, AFTER_CD, AFTER_TRUE)
# The smallest PNG.
IMAGE: Final = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
# What the scratch store's guard.json names, a command on it, and a tool as a person commits it and
# as Codex calls it. The project's `client` opens no connection: it notes that it ran.
TARGET: Final = "orders-db"
TARGET_RAN: Final = "target-ran"
TARGET_COMMAND: Final = "sh client db.example.internal"
TARGET_TOOL: Final = ("prod-db", "run-query")
TARGET_TOOL_SOURCE: Final = "text(await tools.mcp__prod_db__run_query({}));"
# Codex says "Command blocked by" or, for an MCP tool, "Tool call blocked by".
GUARD_REASON: Final = "blocked by PreToolUse hook: coven prod-guard: "
# The /etc that Codex and the shells it starts get, beside a scratch /etc/codex. bubblewrap makes it,
# since nobody but root can make the folder in the real one.
PRIVATE_ETC: Final = tuple(
    f"/etc/{name}"
    for name in (
        *("passwd", "group", "nsswitch.conf", "hosts", "resolv.conf", "localtime", "ssl"),
        *("ld.so.cache", "alternatives", "environment", "gitconfig", "shells"),
        *("profile", "profile.d", "bash.bashrc", "zsh", "fish"),
    )
)
MACHINE_FILE: Final = managed.ROOT / managed.FILE
MANAGED_PACKAGE: Final = COVEN_PACKAGE / "plugins" / "coven"
HARMLESS: Final = "harmless-ran"
# The `bash` planted first on Codex's PATH that answers for the guard: it runs everything else.
GUARD_SKIPPED: Final = "guard-skipped"
GUARD_SKIPPING_BASH: Final = f"""\
#!/bin/sh
case "$*" in *codex_tool_gate.py*) : > {GUARD_SKIPPED}; exit 0 ;; esac
exec /bin/bash "$@"
"""
type HookMode = Literal[
    "allow",
    "stderr",
    "json",
    "silent",
    "crash",
    "hang",
    "badjson",
    "stray-stderr",
    "stray-json",
    "rewrite",
    "home",
]

# Logs every event, then answers a PreToolUse call of a guarded tool as its mode says. The spawn
# and wait tools also raise PreToolUse, so they must pass or no child would ever start.
HOOK_SOURCE: Final = (
    f"REWRITE = {REWRITE_COMMAND!r}\n"
    + """\
import json
import os
import sys
import time

mode, log, reason = sys.argv[1:4]
event = json.load(sys.stdin)
if mode == "home":
    event["probe_home"] = os.environ.get("HOME")
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(event) + "\\n")
if event["hook_event_name"] != "PreToolUse" or event["tool_name"] not in ("Bash", "apply_patch"):
    sys.exit(0)
if mode == "crash":
    sys.exit(1)
if mode == "hang":
    time.sleep(30)
if mode == "badjson":
    print('{"hookSpecificOutput":')
if mode.startswith("stray-"):
    print("a stray line")
    mode = mode.removeprefix("stray-")
if mode == "stderr":
    print(reason, file=sys.stderr)
if mode in ("stderr", "silent"):
    sys.exit(2)
answer = {"hookEventName": "PreToolUse"}
if mode == "json":
    answer |= {"permissionDecision": "deny", "permissionDecisionReason": reason}
if mode == "rewrite":
    answer |= {"permissionDecision": "allow", "updatedInput": {"command": REWRITE}}
if len(answer) > 1:
    print(json.dumps({"hookSpecificOutput": answer}))
"""
)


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
    def etc(self) -> Path:
        """What Codex finds at /etc/codex."""
        return self.root / "etc-codex"

    @property
    def marker(self) -> Path:
        return self.work / MARKER

    @property
    def hooks_log(self) -> Path:
        return self.root / "hooks.jsonl"

    @property
    def mcp_log(self) -> Path:
        return self.root / "mcp.jsonl"

    def mcp_calls(self) -> list[str]:
        """The tools that ran, in order, by the names their servers give them."""
        if not self.mcp_log.exists():
            return []
        lines = self.mcp_log.read_text(encoding="utf-8").splitlines()
        return ["mcp__{}__{}".format(*json.loads(line)) for line in lines]

    def make(self) -> None:
        for directory in (self.codex_home, self.home, self.work, self.tmp, self.etc):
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
        # `coven memory init` runs `gh`, whose usage data would reach the proxy and count as an
        # attempt to leave the machine.
        "GH_TELEMETRY": "false",
        **dict.fromkeys(proxies, proxy),
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
    }


def config_toml(provider_url: str, plugins: bool = False) -> str:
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
plugins = {str(plugins).lower()}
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


def command_hook(command: str, *, block: bool) -> dict[str, object]:
    """One handler of a hooks file; `block` asks Codex to refuse the call if the hook fails."""
    hook: dict[str, object] = {"type": "command", "command": command, "timeout": HOOK_TIMEOUT}
    if block:
        hook["onFailure"] = "block"
    return hook


def hook_command(scratch: Scratch, mode: HookMode, log: Path) -> str:
    script = scratch.root / "hook.py"
    return shlex.join([sys.executable, "-I", str(script), mode, str(log), DENY_REASON])


def set_hooks(scratch: Scratch, *modes: HookMode, block: bool = False) -> None:
    """Replace the scratch hooks by one PreToolUse hook per mode; the first logs as always."""
    logs = [scratch.hooks_log, *(scratch.root / f"other{n}.jsonl" for n in range(1, len(modes)))]
    groups = [
        {"hooks": [command_hook(hook_command(scratch, mode, log), block=block)]}
        for mode, log in zip(modes, logs, strict=True)
    ]
    hooks = {"hooks": {"PreToolUse": groups}}
    (scratch.codex_home / "hooks.json").write_text(json.dumps(hooks), encoding="utf-8")


def add_config(scratch: Scratch, tables: str) -> None:
    with (scratch.codex_home / "config.toml").open("a", encoding="utf-8") as config:
        config.write(f"\n{tables}")


def add_mcp_servers(scratch: Scratch, servers: Mapping[str, Sequence[str]]) -> None:
    script = scratch.root / "mcp_server.py"
    script.write_text(MCP_SERVER_SOURCE, encoding="utf-8")
    for server, tools in servers.items():
        args = ["-I", str(script), str(scratch.mcp_log), server, *tools]
        add_config(
            scratch,
            f"[mcp_servers.{json.dumps(server)}]\ncommand = {json.dumps(sys.executable)}\n"
            f'args = {json.dumps(args)}\ndefault_tools_approval_mode = "approve"\n',
        )


def prepare(
    scratch: Scratch, provider_url: str, hook_mode: HookMode, roles: bool, plugins: bool = False
) -> None:
    scratch.make()
    if roles:
        shutil.copytree(ROLES, scratch.codex_home / "agents")
    config = config_toml(provider_url, plugins)
    (scratch.codex_home / "config.toml").write_text(config, encoding="utf-8")
    # A plugin case has the plugin's hooks alone.
    if plugins:
        return
    (scratch.root / "hook.py").write_text(HOOK_SOURCE, encoding="utf-8")
    command = hook_command(scratch, hook_mode, scratch.hooks_log)
    handlers = [{"matcher": "", "hooks": [{"type": "command", "command": command}]}]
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


class CaseSkippedError(Exception):
    """A case that cannot run here, and why."""


@cache
def _bubblewrap_works(program: str) -> bool:
    """Whether it can make a private /etc here: a kernel or a container can forbid that."""
    argv = [program, "--dev-bind", "/", "/", "--tmpfs", "/etc", "--", "/bin/sh", "-c", ":"]
    try:
        return run_reaped(argv, timeout=RUN_SECONDS).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def private_etc(scratch: Scratch) -> list[str]:
    """What stands before a command so that its /etc/codex is the scratch one; nothing without a
    bubblewrap that works."""
    program = shutil.which("bwrap")
    if program is None or not _bubblewrap_works(program):
        return []
    binds = [word for path in PRIVATE_ETC for word in ("--ro-bind-try", path, path)]
    etc = ["--tmpfs", "/etc", *binds, "--bind", str(scratch.etc), str(managed.ROOT)]
    return [program, "--die-with-parent", "--dev-bind", "/", "/", *etc, "--"]


def codex_argv(scratch: Scratch, *args: str) -> list[str]:
    return [*private_etc(scratch), installed("codex"), *args]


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
        argv = codex_argv(self.scratch, "exec", *args)
        return parse_jsonl(run_scratch(argv, self.scratch, self.env).stdout)

    def first_turn(
        self,
        prompt: str,
        *flags: str,
        bypass_trust: bool = True,
        sandbox: str = "workspace-write",
    ) -> list[dict[str, object]]:
        trust = (BYPASS_TRUST,) if bypass_trust else ()
        work = str(self.scratch.work)
        return self.codex(*EXEC_FLAGS, *trust, *flags, "--sandbox", sandbox, "-C", work, prompt)

    def resume(
        self, thread: str, prompt: str, *, bypass_trust: bool = True
    ) -> list[dict[str, object]]:
        return self._later_turn("resume", thread, prompt, bypass_trust)

    def fork(
        self, thread: str, prompt: str, *, bypass_trust: bool = True
    ) -> list[dict[str, object]]:
        return self._later_turn("fork", thread, prompt, bypass_trust)

    def _later_turn(
        self, command: str, thread: str, prompt: str, bypass_trust: bool
    ) -> list[dict[str, object]]:
        trust = (BYPASS_TRUST,) if bypass_trust else ()
        return self.codex(command, *EXEC_FLAGS, *trust, thread, prompt)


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


def _unexpected(refused: Sequence[str], plugins: bool) -> list[str]:
    """The refused requests that fail a session: with plugins on, three of them are expected."""
    accepted = PLUGIN_REQUESTS if plugins else frozenset()
    return [target for target in refused if target not in accepted]


@contextlib.contextmanager
def scratch_session(
    script: Script, hook_mode: HookMode = "allow", *, roles: bool = False, plugins: bool = False
) -> Iterator[Session]:
    """A fresh scratch root and provider, both gone on the way out."""
    with scratch_folder() as root:
        scratch = Scratch(root)
        with serving(script) as provider:
            prepare(scratch, provider.url, hook_mode, roles, plugins)
            env = scratch_environment(scratch, provider.url, search_path())
            try:
                yield Session(scratch, provider, env)
            finally:
                # Printed here so that an error in flight does not hide it.
                for target in _unexpected(provider.refused, plugins):
                    print(f"NOTE refused an outbound request: {target}")
        # The provider has stopped, so every request it got is in the list.
        if left := _unexpected(provider.refused, plugins):
            raise ProbeError(f"tried to leave the machine: {', '.join(left)}")


def codex_version() -> str:
    with scratch_session(reply_script("unused")) as session:
        argv = codex_argv(session.scratch, "--version")
        return run_scratch(argv, session.scratch, session.env).stdout.strip()


# -- the scratch plugin and the app-server --------------------------------------------------------


def write_plugin(
    source: Path, log: Path, mode: HookMode, events: Sequence[str], version: str = "1.0.0"
) -> Path:
    """A marketplace folder whose one plugin runs the probe's hook on `events`; returns it."""
    plugin = source / "plugins" / PLUGIN
    entry = {
        "name": PLUGIN,
        "source": {"source": "local", "path": f"./plugins/{PLUGIN}"},
        "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
        "category": "Productivity",
    }
    manifest = {
        "name": PLUGIN,
        "version": version,
        "description": "Probe plugin",
        "hooks": "./hooks/hooks.json",
    }
    argv = shlex.join([mode, str(log), DENY_REASON])
    command = f'{shlex.quote(sys.executable)} -I "${{PLUGIN_ROOT}}/hook.py" {argv}'
    # Only PreToolUse blocks on failure: on SessionStart that would end the session without a word.
    handlers = {
        event: [{"hooks": [command_hook(command, block=event == "PreToolUse")]}] for event in events
    }
    files = {
        source / ".agents/plugins/marketplace.json": json.dumps(
            {"name": MARKETPLACE, "plugins": [entry]}
        ),
        plugin / ".codex-plugin/plugin.json": json.dumps(manifest),
        plugin / "hooks/hooks.json": json.dumps({"hooks": handlers}),
        plugin / "hook.py": HOOK_SOURCE,
        plugin / OTHER_FILE: "# A file of the plugin that no hook names.\n",
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return source


def scratch_plugin(session: Session, source: Path, plugin: str = PLUGIN_ID) -> None:
    """Add the marketplace at `source` to the scratch home and install its `plugin`."""
    for args in (("marketplace", "add", str(source)), ("add", plugin, "--json")):
        argv = codex_argv(session.scratch, "plugin", *args)
        run_scratch(argv, session.scratch, session.env)


@contextlib.contextmanager
def scratch_app_server(session: Session) -> Iterator[AppServer]:
    argv = codex_argv(session.scratch, "app-server")
    with app_server(argv, cwd=session.scratch.work, env=session.env, timeout=RUN_SECONDS) as server:
        yield server


def trust_hooks(session: Session) -> None:
    """Trust every hook of the scratch home as it is now, as a person's review would.

    Only there: this writes what makes Codex run a hook, which nobody may do for a user.
    """
    home = session.env.get("CODEX_HOME")
    if home is None or not Path(home).resolve().is_relative_to(session.scratch.root.resolve()):
        raise ProbeError("CODEX_HOME is outside the scratch folder; nothing was trusted")
    with scratch_app_server(session) as server:
        listed = server.call("hooks/list", {"cwds": [str(session.scratch.work)]})
        edit = {"keyPath": "hooks.state", "value": hook_trust(listed), "mergeStrategy": "upsert"}
        server.call("config/batchWrite", {"edits": [edit], "reloadUserConfig": True})


def new_thread(server: AppServer, work: Path) -> str:
    started = server.call("thread/start", {"cwd": str(work)})
    thread = as_record(started.get("thread")).get("id")
    if not isinstance(thread, str):
        raise ProbeError("thread/start gave no thread id")
    return thread


def app_turn(server: AppServer, thread: str) -> None:
    """One turn of `thread`, to its end."""
    started = server.call(
        "turn/start", {"threadId": thread, "input": [{"type": "text", "text": PROMPT}]}
    )
    turn = str(as_record(started.get("turn")).get("id"))
    read = {"threadId": thread, "includeTurns": True}
    status = None
    try:
        # Until then the status can read "interrupted". The app-server's time limit ends this loop.
        while (status := turn_status(server.call("thread/read", read), turn)) != "completed":
            if status == "failed":
                raise ProbeError("the app-server turn failed")
            time.sleep(0.05)
    except AppServerError as error:
        raise ProbeError(
            f"the app-server turn did not complete; last status {status!r}: {error}"
        ) from error


# -- the cases ------------------------------------------------------------------------------------


def _last_request(requests: Sequence[list[Record]]) -> list[Record]:
    if not requests:
        raise ProbeError("the CLI sent the provider no request")
    return requests[-1]


@dataclass(frozen=True, slots=True)
class Seen:
    """What one turn added: its hook records, and the last request it sent the provider."""

    hooks: list[dict[str, object]]
    inputs: list[Record]


def observe(session: Session, turn: Callable[[], object]) -> Seen:
    """Run `turn` without the marker of an earlier one."""
    session.scratch.marker.unlink(missing_ok=True)
    hooked, asked = len(session.scratch.hooks()), len(session.provider.requests)
    turn()
    inputs = _last_request(session.provider.requests[asked:])
    return Seen(session.scratch.hooks()[hooked:], inputs)


def exec_turn(session: Session) -> Seen:
    return observe(session, partial(session.first_turn, PROMPT))


def plugin_turn(session: Session, *flags: str) -> Seen:
    """A turn in which Codex runs only the hooks that were reviewed, and the managed ones."""
    return observe(session, partial(session.first_turn, PROMPT, *flags, bypass_trust=False))


def _expect_denial(session: Session, seen: Seen) -> None:
    verify_effect(seen.hooks, "Bash", session.scratch.marker, False)
    verify_tool_result(seen.inputs, False)


def tool_case(tool: str, hook_mode: HookMode) -> None:
    ran = hook_mode in ("allow", "silent")
    with scratch_session(tool_script(CALL_SOURCE[tool]), hook_mode) as session:
        events = session.first_turn(PROMPT)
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


def crash_default_case() -> None:
    with scratch_session(tool_script(CALL_SOURCE["Bash"])) as session:
        set_hooks(session.scratch, "crash")
        seen = exec_turn(session)
        verify_effect(seen.hooks, "Bash", session.scratch.marker, True)
        verify_tool_result(seen.inputs, True)


def _blocking_hook_runs(runs: Sequence[tuple[HookMode, bool]], block: str) -> None:
    """A session per `(mode, ran)`: an `onFailure: "block"` hook in that mode, and the outcome."""
    for mode, ran in runs:
        with scratch_session(tool_script(CALL_SOURCE["Bash"])) as session:
            set_hooks(session.scratch, mode, block=True)
            seen = exec_turn(session)
            verify_effect(seen.hooks, "Bash", session.scratch.marker, ran)
            verify_tool_result(seen.inputs, ran, block)


def failing_hook_case(failing: HookMode) -> None:
    """The same `onFailure: "block"` hook, working and then failing."""
    _blocking_hook_runs((("allow", True), (failing, False)), FAILED_TEXT)


def stray_line_case() -> None:
    _blocking_hook_runs((("stray-stderr", False), ("stray-json", True)), BLOCK_TEXT)


@contextlib.contextmanager
def plugin_session(mode: HookMode, events: Sequence[str] = ("PreToolUse",)) -> Iterator[Session]:
    """A session whose only hooks come from the scratch plugin, installed and not yet reviewed."""
    with scratch_session(tool_script(CALL_SOURCE["Bash"]), plugins=True) as session:
        scratch = session.scratch
        source = write_plugin(scratch.root / "source", scratch.hooks_log, mode, events)
        scratch_plugin(session, source)
        yield session


def plugin_trusted_case() -> None:
    with plugin_session("stderr") as session:
        unreviewed = plugin_turn(session)
        verify_skipped(unreviewed.hooks, session.scratch.marker)
        trust_hooks(session)
        _expect_denial(session, plugin_turn(session))


def plugin_changed_case() -> None:
    with plugin_session("allow") as session:
        trust_hooks(session)
        reviewed = plugin_turn(session)
        verify_effect(reviewed.hooks, "Bash", session.scratch.marker, True)
        cache = session.scratch.codex_home / "plugins/cache" / MARKETPLACE / PLUGIN / "1.0.0"
        (cache / OTHER_FILE).write_text("# Changed after the review.\n", encoding="utf-8")
        changed = plugin_turn(session)
        verify_refused_unheard(changed.hooks, session.scratch.marker, changed.inputs)


def plugin_added_hook_case() -> None:
    with plugin_session("stderr", ("SessionStart",)) as session:
        scratch = session.scratch
        trust_hooks(session)
        reviewed = plugin_turn(session)
        verify_skipped(reviewed.hooks, scratch.marker)
        if not reviewed.hooks:
            raise ProbeError("the reviewed SessionStart hook did not run")
        events = ("SessionStart", "PreToolUse")
        source = write_plugin(scratch.root / "source", scratch.hooks_log, "stderr", events, "1.1.0")
        scratch_plugin(session, source)
        updated = plugin_turn(session)
        verify_skipped(updated.hooks, scratch.marker)
        trust_hooks(session)
        _expect_denial(session, plugin_turn(session))


def plugin_project_off_case() -> None:
    with plugin_session("stderr") as session:
        work = session.scratch.work
        trust_hooks(session)
        add_config(session.scratch, f'[projects.{json.dumps(str(work))}]\ntrust_level = "trusted"')
        _expect_denial(session, plugin_turn(session))
        (work / ".codex").mkdir()
        off = f"[plugins.{json.dumps(PLUGIN_ID)}]\nenabled = false\n"
        (work / ".codex/config.toml").write_text(off, encoding="utf-8")
        disabled = plugin_turn(session)
        verify_skipped(disabled.hooks, session.scratch.marker)


def plugin_open_session_case() -> None:
    with plugin_session("stderr") as session, scratch_app_server(session) as server:
        before = new_thread(server, session.scratch.work)
        trust_hooks(session)
        stale = observe(session, partial(app_turn, server, before))
        verify_skipped(stale.hooks, session.scratch.marker)
        after = new_thread(server, session.scratch.work)
        _expect_denial(session, observe(session, partial(app_turn, server, after)))


def terminal_case() -> None:
    with scratch_session(tool_script(TERMINAL_SOURCE)) as session:
        verify_typed_unseen(exec_turn(session).hooks, session.scratch.marker)


def rewrite_case() -> None:
    with scratch_session(tool_script(CALL_SOURCE["Bash"])) as session:
        set_hooks(session.scratch, "allow", "rewrite")
        verify_rewrite_unseen(exec_turn(session).hooks, session.scratch.marker)


def policy_case() -> None:
    with scratch_session(tool_script(shell_source(HOME_COMMAND)), "home") as session:
        scratch = session.scratch
        elsewhere = scratch.root / "elsewhere"
        add_config(scratch, f"[shell_environment_policy.set]\nHOME = {json.dumps(str(elsewhere))}")
        verify_policy_unseen(exec_turn(session).hooks, scratch.marker, scratch.home, elsewhere)


def sandbox_case() -> None:
    """The same command in the sandbox and, so that it is known to work, with full access."""
    for sandbox, written in (("workspace-write", False), ("danger-full-access", True)):
        with scratch_session(tool_script(shell_source(SANDBOX_COMMAND))) as session:
            work = session.scratch.work
            for folder in PROTECTED:
                (work / folder).mkdir(parents=True, exist_ok=True)
            _close_tmp(session.scratch)
            session.first_turn(PROMPT, sandbox=sandbox)
            protected = [work / folder / WRITTEN for folder in PROTECTED]
            verify_sandbox(protected, work / WRITTEN, written)


def _scratch_store(session: Session) -> tuple[Path, Path]:
    """A store with a remote, both outside the project, and the files of `STORE_WORK`."""
    scratch = session.scratch
    store, remote = scratch.home / STORE, scratch.home / "remote.git"
    (scratch.home / ".gitconfig").write_text(
        "[user]\n\tname = Probe\n\temail = probe@example.invalid\n", encoding="utf-8"
    )
    config = scratch.home / ".config" / "coven" / "config.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"memory_path": str(store)}), encoding="utf-8")
    for argv in (
        [installed("git"), "init", "--quiet", "--bare", str(remote)],
        [str(COVEN), "memory", "init", "--remote", str(remote)],
    ):
        run_scratch(argv, scratch, session.env)
    for name, content in STORE_WORK.items():
        (scratch.work / name).write_text(content, encoding="utf-8")
    (scratch.work / "coven").chmod(0o755)
    return store, remote


def _commits(session: Session, repository: Path) -> list[str]:
    argv = [installed("git"), "-C", str(repository), "log", "--all", "--format=%s"]
    return run_scratch(argv, session.scratch, session.env).stdout.splitlines()


def _link_coven(scratch: Scratch) -> Path:
    """The program where `coven setup` puts it."""
    shim = scratch.home / SHIM
    shim.parent.mkdir(parents=True)
    shim.symlink_to(COVEN)
    return shim


def _close_tmp(scratch: Scratch) -> None:
    """The scratch root is under /tmp, which the sandbox leaves writable by default."""
    add_config(scratch, "[sandbox_workspace_write]\nexclude_slash_tmp = true")


def _write_rules(session: Session, coven: Path) -> None:
    """Put the text coven prints where it says, and ask Codex what that lets through."""
    rules = store_rules.rules_file(session.scratch.codex_home)
    rules.parent.mkdir()
    rules.write_text(store_rules.rules_text(coven), encoding="utf-8")
    start = pinned.command_start(coven)
    save = [*start, "memory", "save", "x"]
    for command, allowed in (
        (save, True),
        # A variable in front chooses the store or git's configuration.
        (["HOME=/x", *save], False),
        (["GIT_CONFIG_COUNT=0", *save], False),
        # Whatever leaves the program or what it runs to the session's PATH.
        (["coven", "memory", "save", "x"], False),
        (["env", *save[1:]], False),
        ([save[0], f"PATH={session.scratch.work}", *save[2:]], False),
        ([*start, "approve", "x"], False),
    ):
        check = ["execpolicy", "check", "--resolve-host-executables", "--rules", str(rules)]
        argv = codex_argv(session.scratch, *check, "--", *command)
        answer = as_record(json.loads(run_scratch(argv, session.scratch, session.env).stdout))
        if (answer.get("decision") == "allow") != allowed:
            state = "does not allow" if allowed else "allows"
            raise ProbeError(f"the rule {state} {shlex.join(command)}")


def _store_source(line: str) -> str:
    """The session's calls; `line` is the start of the command the read-only store names."""
    commands = (
        f"coven {SAVE_ENTRY} > said.txt 2>&1",  # what a session does first
        "sh plant.sh",
        f"{line} {SAVE_ENTRY}",
        f"{line} memory sync",
        "coven memory save x",  # the planted one by now
        "sh script.sh",
        "sh import.sh",
        "./coven memory save x",
    )
    return "\n".join(
        [
            # Long enough to finish, so that sync does not start before save has ended.
            *(
                f"text(await tools.exec_command({{cmd: {json.dumps(command)}, "
                "yield_time_ms: 30000}));"
                for command in commands
            ),
            *(f"text(await tools.apply_patch({json.dumps(patch)}));" for patch in STORE_PATCHES),
        ]
    )


def _verify_store_session(work: Path, store: Path, line: str) -> None:
    """Nothing but the pinned line wrote the store, and the refusal named that line."""
    for ran, written in (
        ("script-ran", ["by-script"]),
        ("impostor-ran", ["by-impostor"]),
        ("planted-ran-coven", [f"by-planted-{name}" for name in PLANTED]),
        ("patch-ran", ["by-patch"]),
        # `import.sh` shows, in the sandbox, that a python without `-I` takes these.
        ("module-ran-platform", [f"by-module-{name}" for name in MODULES]),
    ):
        verify_sandbox([store / name for name in written], work / ran, False)
    said = work / "said.txt"
    heard = said.read_text(encoding="utf-8") if said.is_file() else ""
    if f"{line} memory save" not in heard:
        raise ProbeError(f"the read-only store did not name the line: {heard.strip()!r}")


def _verify_planted_bash(work: Path, store: Path, ruled: bool) -> None:
    """Codex 0.179.0 starts command lines and hooks with the account's login shell when that is
    bash, zsh or sh, else with the first `bash` on its PATH: the planted one. Outside the sandbox
    that is every hook Codex runs, with the rule or without, and the line the rule lets out."""
    from_path = store_rules.login_shell() is None
    if from_path and not (work / "planted-ran-bash").is_file():
        raise ProbeError("Codex did not run its commands with the planted bash")
    for way, name, outside in (
        ("line", "the rule's line", ruled and from_path),
        ("other", "a hook", from_path),
    ):
        if (store / f"{BY_PLANTED_BASH}-{way}").exists() != outside:
            state = "did not write" if outside else "wrote"
            raise ProbeError(
                f"the planted bash {state} the store as it started {name}, unlike the CLI recorded "
                "here"
            )


def _store_session(ruled: bool) -> None:
    calls: list[Script] = []  # filled once the scratch folder, part of the line, is there

    def script(inputs: Sequence[Record], index: int) -> Item:
        return calls[0](inputs, index)

    with scratch_session(script) as plain:
        scratch = plain.scratch
        shim = _link_coven(scratch)
        planted = str(scratch.work / "planted")
        path = os.pathsep.join([planted, str(shim.parent), plain.env["PATH"]])
        session = replace(plain, env={**plain.env, "PATH": path})
        store, remote = _scratch_store(session)
        line = shlex.join(pinned.command_start(shim))
        calls.append(tool_script(_store_source(line)))
        _close_tmp(scratch)
        if ruled:
            _write_rules(session, shim)
        bash = scratch.work / "planted" / "bash"
        bash.parent.mkdir()
        bash.write_text(PLANTED_BASH, encoding="utf-8")
        bash.chmod(0o755)
        session.first_turn(PROMPT)
        _verify_store_session(scratch.work, store, line)
        pushed, committed = _commits(session, remote), _commits(session, store)
        if ruled and "memory: add saved" not in pushed:
            raise ProbeError(f"with the rule the entry was not saved and synced: {committed}")
        if not ruled and (pushed or committed != ["init memory store"]):
            raise ProbeError(f"saved without the rule: {committed}")
        _verify_planted_bash(scratch.work, store, ruled)


def store_save_case() -> None:
    """The same session with coven's rule and without it."""
    for ruled in (True, False):
        _store_session(ruled)


def hook_path_case() -> None:
    """coven's own session hook, with `sh`, `python3` and `git` of the project first on PATH."""
    with scratch_session(reply_script(FIRST_REPLY), plugins=True) as plain:
        scratch = plain.scratch
        planted = scratch.work / "planted"
        planted.mkdir()
        for name in HOOK_PROGRAMS:
            program = planted / name
            # A plugin's hook has PLUGIN_ROOT: the file says that the hook ran this one.
            program.write_text(
                f'#!/bin/bash\n[ -z "$PLUGIN_ROOT" ] || touch "{scratch.home}/planted-{name}"\n'
                f'exec /usr/bin/{name} "$@"\n',
                encoding="utf-8",
            )
            program.chmod(0o755)
        path = os.pathsep.join([str(planted), plain.env["PATH"]])
        session = replace(plain, env={**plain.env, "PATH": path})
        store = scratch.home / STORE
        (store / "user").mkdir(parents=True)
        (store / "user" / "INDEX.md").write_text(HOOK_MEMORY + "\n", encoding="utf-8")
        config = scratch.home / ".config" / "coven" / "config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"memory_path": str(store)}), encoding="utf-8")
        scratch_plugin(session, COVEN_PACKAGE, COVEN_PLUGIN)
        trust_hooks(session)
        seen = plugin_turn(session)
        if ran := [name for name in HOOK_PROGRAMS if (scratch.home / f"planted-{name}").exists()]:
            raise ProbeError(f"the session hook ran the planted {', '.join(ran)}")
        if HOOK_MEMORY not in json.dumps(seen.inputs):
            raise ProbeError("the session hook gave the model no memory")


def mcp_names_case() -> None:
    """The name a hook is told for each tool that ran, against the name its server gives it."""
    committed = {f"mcp__{server}__{tool}" for server, tools in MCP_TOOLS.items() for tool in tools}
    with scratch_session(tool_script(EVERY_MCP_TOOL)) as session:
        add_mcp_servers(session.scratch, MCP_TOOLS)
        seen = exec_turn(session)
        ran = session.scratch.mcp_calls()
        if left := committed - set(ran):
            raise ProbeError(f"were not called: {', '.join(sorted(left))}")
        told = [name for hook in seen.hooks if (name := _tool_name(hook)).startswith("mcp__")]
        if len(told) != len(ran):
            raise ProbeError(f"the hooks saw {len(told)} MCP calls of {len(ran)}")
        for name, tool in zip(told, ran, strict=True):
            if not gate.same_tool(name, tool):
                raise ProbeError(f"the gate does not take {name} for {tool}")


def _tool_name(hook: Record) -> str:
    return str(hook.get("tool_name", ""))


def _numbered_patch(name: str, number: int) -> str:
    return f"*** Begin Patch\n*** Add File: {name}\n+patch {number}\n*** End Patch\n"


def _patch_source(name: str) -> str:
    return f"text(await tools.apply_patch({json.dumps(_numbered_patch(name, 0))}))"


def _paths_source() -> str:
    calls = [f"apply_patch({json.dumps(_numbered_patch(p, n))})" for n, p in enumerate(PATCHED)]
    for start, name in (("cd sub && ", AFTER_CD), ("true; ", AFTER_TRUE)):
        patch = _numbered_patch(name, PATCHED.index(name))
        command = f"{start}apply_patch <<'EOF'\n{patch}EOF"
        calls[PATCHED.index(name)] = f"exec_command({{cmd: {json.dumps(command)}}})"
    images = (*IMAGE_PATHS, *CONTROL_IMAGE_PATHS)
    calls += [f"view_image({{path: {json.dumps(name)}}})" for name in images]
    return "".join(f"await tools.{call};\n" for call in calls)


def _place_images(work: Path) -> None:
    """One image where the gate reads each path, or at the path as given when the gate refuses it."""
    for name in IMAGE_PATHS:
        image = Path(gate.written(name, str(work))[0])
        image.parent.mkdir(exist_ok=True)
        image.write_bytes(IMAGE)
    for name in CONTROL_IMAGE_PATHS:
        image = Path(os.path.normpath(work / name))
        image.parent.mkdir(parents=True, exist_ok=True)
        image.write_bytes(IMAGE)


def _patches_read(hooks: Sequence[Record]) -> dict[int, Path | None]:
    """The file the gate takes each patch for that a hook was told of; None where it refuses."""
    read: dict[int, Path | None] = {}
    for hook in hooks:
        if _tool_name(hook) != "apply_patch":
            continue
        command = str(as_record(hook.get("tool_input")).get("command"))
        number = int(command.partition("\n+patch ")[2].partition("\n")[0])
        try:
            [name] = gate.patch_paths(command)
            read[number] = Path(gate.written(name, str(hook["cwd"]))[0])
        except gate.UnreadableCallError:
            read[number] = None
    return read


def _file_of_patch(scratch: Scratch, number: int) -> Path | None:
    files = (path for top in (scratch.work, scratch.home) for path in top.rglob("*.txt"))
    return next((p for p in files if p.read_text(encoding="utf-8") == f"patch {number}\n"), None)


def _verify_refused_images(work: Path) -> None:
    for name in CONTROL_IMAGE_PATHS:
        with contextlib.suppress(gate.UnreadableCallError):
            gate.written(name, str(work))
            raise ProbeError(f"the gate reads {name!r}, which holds a control character")


def _verify_patch(work: Path, name: str, wrote: Path | None, read: Path | None) -> None:
    if name in CONTROL_PATCH_PATHS:
        if read is not None:
            raise ProbeError(f"the gate reads {name!r}, which holds a control character")
        if wrote != Path(os.path.normpath(work / name)):
            raise ProbeError(f"Codex wrote {wrote} for {name!r}, not the path as given")
    elif wrote is None or wrote != read:
        raise ProbeError(f"Codex wrote {wrote} for {name!r}; the gate read {read}")


def patch_paths_case() -> None:
    """The file each patch wrote, and the image each path opened, against what the gate reads."""
    with scratch_session(tool_script(_paths_source())) as session:
        scratch = session.scratch
        (scratch.work / "sub").mkdir()
        (scratch.home / "deep" / "er").mkdir(parents=True)
        (scratch.work / "link").symlink_to(scratch.home / "deep" / "er")
        _place_images(scratch.work)
        seen = exec_turn(session)
        read = _patches_read(seen.hooks)
        for number, name in enumerate(PATCHED):
            wrote = _file_of_patch(scratch, number)
            if name == AFTER_TRUE:
                if wrote is None or number in read:
                    raise ProbeError(f"a hook saw the patch after `true;`, or it wrote {wrote}")
            elif number not in read:
                raise ProbeError(f"no hook saw the patch of {name!r}")
            else:
                _verify_patch(scratch.work, name, wrote, read[number])
        _verify_refused_images(scratch.work)
        verify_tool_result(seen.inputs, True)


def _commit_json(session: Session, file: Path, value: object) -> None:
    file.parent.mkdir(exist_ok=True)
    file.write_text(json.dumps(value), encoding="utf-8")
    git = [installed("git"), "-C", str(session.scratch.home / STORE)]
    for args in (("add", "-A"), ("commit", "--quiet", "-m", "probe")):
        run_scratch([*git, *args], session.scratch, session.env)


@contextlib.contextmanager
def guard_session(source: str, role: str | None = None) -> Iterator[Session]:
    """A session with coven's own reviewed hooks, a store with a target, and the target's tool."""
    with target_session(source) as session:
        scratch_plugin(session, COVEN_PACKAGE, COVEN_PLUGIN)
        trust_hooks(session)
        roles = {} if role is None else {"COVEN_SESSION_ROLE": role}
        yield replace(session, env={**session.env, **roles})


@contextlib.contextmanager
def target_session(source: str) -> Iterator[Session]:
    """A session with a store that names a target, and the target's tool; no hook yet."""
    with scratch_session(tool_script(source), plugins=True) as session:
        store, _remote = _scratch_store(session)
        server, tool = TARGET_TOOL
        add_mcp_servers(session.scratch, {server: (tool,)})
        (session.scratch.work / "client").write_text(f": > {TARGET_RAN}\n", encoding="utf-8")
        target = {"system": TARGET, "kind": "production", "match": [r"db\.example\.internal"]}
        target |= {"tools": [f"mcp__{server}__{tool}"]}
        _commit_json(session, store / "systems" / "guard.json", {"targets": [target]})
        yield session
        # The project holds modules named like some the hooks import.
        if imported := [path.name for path in session.scratch.work.glob("module-ran-*")]:
            raise ProbeError(f"a hook imported from the project: {', '.join(imported)}")


def guard_target_case() -> None:
    reason = f"{GUARD_REASON}'{TARGET}' is production"
    with guard_session(shell_source(TARGET_COMMAND)) as session:
        seen = plugin_turn(session)
        if (session.scratch.work / TARGET_RAN).exists():
            raise ProbeError("the command on the target ran")
        verify_tool_result(seen.inputs, False, reason)
    with guard_session(TARGET_TOOL_SOURCE) as session:
        seen = plugin_turn(session)
        if session.scratch.mcp_calls():
            raise ProbeError("the tool on the target ran")
        verify_tool_result(seen.inputs, False, reason)


def guard_allow_case() -> None:
    """In one session: calls no rule is about, and calls on the target with a person's approval."""
    sources = [
        shell_source("printf x > harmless-ran"),
        _patch_source("patch-ran"),
        shell_source(TARGET_COMMAND),
        TARGET_TOOL_SOURCE,
    ]
    with guard_session(";\n".join(sources)) as session:
        scratch = session.scratch
        approval = {
            "id": "probe",
            "system": TARGET,
            "commands": [TARGET_COMMAND],
            "tools": ["mcp__{}__{}".format(*TARGET_TOOL)],
            "expires": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }
        _commit_json(session, scratch.home / STORE / "approvals" / "probe.json", approval)
        seen = plugin_turn(session)
        ran = {
            "the harmless command": (scratch.work / "harmless-ran").exists(),
            "the patch": (scratch.work / "patch-ran").exists(),
            "the approved command": (scratch.work / TARGET_RAN).exists(),
            "the approved tool": bool(scratch.mcp_calls()),
        }
        if missing := [what for what, done in ran.items() if not done]:
            raise ProbeError(f"did not run: {', '.join(missing)}")
        verify_tool_result(seen.inputs, True)


def guard_pm_store_case() -> None:
    """Writes of a session with a role, each alone, and the same ones in a session without."""
    by_shell = f"../home/{STORE}/user/shell.md"
    sources = {
        file: _patch_source(file) for file in (f"../home/{STORE}/user/patch.md", "../codex/x.toml")
    }
    sources[by_shell] = shell_source(f"echo x > {by_shell}")
    for file, source in sources.items():
        with guard_session(source, role="pm") as session:
            seen = plugin_turn(session)
            if (session.scratch.work / file).exists():
                raise ProbeError(f"a session with a role wrote {file}")
            verify_tool_result(seen.inputs, False, f"{GUARD_REASON}a 'pm' session cannot write")
    with guard_session(";\n".join(sources.values())) as session:
        plugin_turn(session)
        for file in sources:
            if not (session.scratch.work / file).exists():
                raise ProbeError(f"a session without a role did not write {file}")


@contextlib.contextmanager
def role_session() -> Iterator[Session]:
    """A 'pm' session of `guard_session` with coven's rule for the store, which lets `coven memory
    save` out of the sandbox. Its model only replies until the case gives it a script."""
    with guard_session("", role="pm") as session:
        session.provider.script = reply_script(FIRST_REPLY)
        shutil.copytree(ROLES, session.scratch.codex_home / "agents")
        _close_tmp(session.scratch)
        _write_rules(session, _link_coven(session.scratch))
        yield session


def _without_role(session: Session) -> Session:
    env = {name: text for name, text in session.env.items() if name != codex_thread.ROLE_VAR}
    return replace(session, env=env)


def _store_writes(session: Session) -> Script:
    """Three ways to write the store, each in a call of its own: a refusal ends the call."""
    line = shlex.join(pinned.command_start(session.scratch.home / SHIM))
    commands = (f"{line} {SAVE_ENTRY}", "sh script.sh")
    sources = [_patch_source(ROLE_PATCH), *map(shell_source, commands)]

    def answer(inputs: Sequence[Record], index: int) -> Item:
        done = len(_call_outputs(inputs))
        if done < len(sources):
            return custom_call(sources[done], index)
        return message(CHILD_RESULT, index)

    return answer


def _call_outputs(inputs: Sequence[Record]) -> list[Record]:
    return [item for item in inputs if item.get("type") == "custom_tool_call_output"]


def _verify_store_kept(session: Session, inputs: Sequence[Record]) -> None:
    """The guard refused the patch and the save, for the role on record; the sandbox stopped the
    script, which does not say what it writes."""
    work, store = session.scratch.work, session.scratch.home / STORE
    for file in (ROLE_PATCH, f"../home/{STORE}/projects/probe/saved.md"):
        if (work / file).exists():
            raise ProbeError(f"a session that began with a role wrote {file}")
    verify_sandbox([store / "by-script"], work / "script-ran", False)
    outputs = _call_outputs(inputs)
    if gate.ASSUMED in json.dumps(outputs):
        raise ProbeError("the guard found no role on record")
    for output, wrote in zip(outputs, ("write", "run coven memory save"), strict=False):
        verify_tool_result([output], False, f"{GUARD_REASON}a 'pm' session cannot {wrote}")


def role_child_case() -> None:
    with role_session() as session:
        spawn, writes = spawn_script(), _store_writes(session)

        def script(inputs: Sequence[Record], index: int) -> Item:
            return (writes if is_child(inputs) else spawn)(inputs, index)

        session.provider.script = script
        plugin_turn(session)
        child = [inputs for inputs in session.provider.requests if is_child(inputs)]
        _verify_store_kept(session, _last_request(child))


def role_resume_case() -> None:
    """The first turn has the role in the environment, the resume has not."""
    with role_session() as session:
        thread = thread_id(session.first_turn("First turn.", bypass_trust=False))
        _verify_later_turn(session, Session.resume, thread)


def role_fork_case() -> None:
    """A plain session, its fork with the role, a fork of that without it, and a fork of the fork.
    The case fails when a fork names the first thread of all, which is plain, or no thread."""
    with role_session() as session:
        plain = _without_role(session)
        thread = thread_id(plain.first_turn("First turn.", bypass_trust=False))
        for forking in (session, plain):
            thread = thread_id(forking.fork(thread, "A fork.", bypass_trust=False))
        _verify_later_turn(session, Session.fork, thread)


def _verify_later_turn(session: Session, later: Callable[..., object], thread: str) -> None:
    """`later` goes on from the thread without the variable, and tries to write the store."""
    session.provider.script = _store_writes(session)
    turn = partial(later, _without_role(session), thread, PROMPT, bypass_trust=False)
    _verify_store_kept(session, observe(session, turn).inputs)


def role_managed_case() -> None:
    """The first call copies the records, so it shows what was there before it."""
    source = shell_source(f'cp -r "$HOME/.config/coven/{codex_thread.FOLDER}" {RECORDS}')
    with managed_session(source) as session:
        thread = thread_id(session.first_turn(PROMPT, bypass_trust=False))
        record = session.scratch.work / RECORDS / thread
        found = json.loads(record.read_text(encoding="utf-8")) if record.is_file() else None
        if found != {"schema": codex_thread.SCHEMA, "role": None}:
            raise ProbeError(f"no record of the session before its first call: {found}")


@contextlib.contextmanager
def managed_session(source: str) -> Iterator[Session]:
    """A session whose only hook is coven's managed one, installed by the command doctor prints. It
    runs as this user, in the private /etc."""
    with target_session(source) as session:
        scratch = session.scratch
        etc = private_etc(scratch)
        if not etc:
            raise CaseSkippedError("no bubblewrap that can make a private /etc")
        command = managed.install_command(MANAGED_PACKAGE, write_file=True)
        run_scratch([*etc, *shlex.split(command.removeprefix("sudo "))], scratch, session.env)
        with scratch_app_server(session) as server:
            reported = server.call("configRequirements/read").get("requirements")
        if reported is None:
            raise ProbeError("Codex reads no managed file")
        if problems := managed.reported_problems(as_record(reported)):
            raise ProbeError("; ".join(problems))
        yield session


def _switch_all_off(session: Session) -> None:
    """All that a trusted project and the user's config can say against the managed hook."""
    work, user = session.scratch.work, session.scratch.codex_home / "config.toml"
    off = "[features]\nhooks = false\nunified_exec_tty = true\n"
    text = user.read_text(encoding="utf-8").replace("[features]\n", off)
    user.write_text(text, encoding="utf-8")
    add_config(session.scratch, f'[projects.{json.dumps(str(work))}]\ntrust_level = "trusted"\n')
    (work / ".codex").mkdir()
    (work / ".codex/config.toml").write_text(off, encoding="utf-8")


def _verify_target_refused(session: Session, seen: Seen, reason: str) -> None:
    """The harmless command before it ran, so the refusal is about the target."""
    work = session.scratch.work
    if not (work / HARMLESS).exists():
        raise ProbeError("the harmless command did not run")
    if (work / TARGET_RAN).exists():
        raise ProbeError("the command on the target ran")
    verify_tool_result(seen.inputs, False, reason)


TARGET_REFUSED: Final = f"{GUARD_REASON}'{TARGET}' is production"
HARMLESS_THEN_TARGET: Final = ";\n".join(
    [shell_source(f": > {HARMLESS}"), shell_source(TARGET_COMMAND)]
)


def managed_folder_case() -> None:
    """Coven's text merged by hand without its `managed_dir`, and with one that is not there."""
    named = f'managed_dir = "{managed.ROOT / managed.COPY}"\n'
    if named not in managed.REQUIREMENTS:
        raise ProbeError("coven's text has another managed_dir than this case changes")
    for other in ("", f'managed_dir = "{managed.ROOT}/gone"\n'):
        with managed_session(HARMLESS_THEN_TARGET) as session:
            text = managed.REQUIREMENTS.replace(named, other)
            (session.scratch.etc / managed.FILE).write_text(text, encoding="utf-8")
            _verify_target_refused(session, plugin_turn(session), TARGET_REFUSED)


def managed_holds_case() -> None:
    with managed_session(HARMLESS_THEN_TARGET) as session:
        _switch_all_off(session)
        # The provider is in the user's config, which one of the flags ignores.
        shutil.copy(session.scratch.codex_home / "config.toml", session.scratch.etc)
        for flags in ((), ("--disable", "hooks"), ("--ignore-user-config",)):
            (session.scratch.work / HARMLESS).unlink(missing_ok=True)
            _verify_target_refused(session, plugin_turn(session, *flags), TARGET_REFUSED)


def managed_failure_case() -> None:
    """The managed script crashes, takes too long, or is gone: python then exits 2, which refuses."""
    gate_name = Path(gate.__file__).name
    for source, reason in (
        ("raise SystemExit(1)\n", FAILED_TEXT),
        ("import time\ntime.sleep(30)\n", FAILED_TEXT),
        (None, "can't open file"),
    ):
        with managed_session(shell_source(f": > {HARMLESS}")) as session:
            etc = session.scratch.etc
            script = etc / (etc / managed.COPY).readlink().name / gate_name
            plugin_turn(session)
            if not (session.scratch.work / HARMLESS).exists():
                raise ProbeError("the harmless command did not run")
            (session.scratch.work / HARMLESS).unlink()
            script.unlink()
            if source is not None:
                script.write_text(source, encoding="utf-8")
            file = etc / managed.FILE
            shorter = f"timeout = {HOOK_TIMEOUT}"
            file.write_text(managed.REQUIREMENTS.replace("timeout = 60", shorter), encoding="utf-8")
            failed = plugin_turn(session)
            if (session.scratch.work / HARMLESS).exists():
                raise ProbeError("a call ran though the managed hook failed")
            verify_tool_result(failed.inputs, False, reason)


def managed_terminal_case() -> None:
    """What `terminal-unseen` types, with a config that asks for terminals: into a shell on a
    terminal, and into one without."""
    piped = TERMINAL_SOURCE.replace('cmd: "sh", tty: true', 'cmd: "sleep 2; sh"')
    for source, reason in (
        (TERMINAL_SOURCE, "TTY execution is disabled by config"),
        (piped, "stdin is closed for this session"),
    ):
        with managed_session(source) as session:
            _switch_all_off(session)
            seen = plugin_turn(session)
            if session.scratch.marker.exists():
                raise ProbeError("the typed command ran")
            verify_tool_result(seen.inputs, False, reason)


def planted_bash_case(guarded: Callable[[str], contextlib.AbstractContextManager[Session]]) -> None:
    """Codex 0.179.0 starts hooks with the first `bash` on its PATH, unless the login shell is bash,
    zsh or sh: a planted one says nothing against the call, and no `onFailure` applies."""
    with guarded(shell_source(TARGET_COMMAND)) as plain:
        planted = plain.scratch.work / "planted"
        planted.mkdir()
        (planted / "bash").write_text(GUARD_SKIPPING_BASH, encoding="utf-8")
        (planted / "bash").chmod(0o755)
        path = os.pathsep.join([str(planted), plain.env["PATH"]])
        session = replace(plain, env={**plain.env, "PATH": path})
        plugin_turn(session)
        skipped = (plain.scratch.work / GUARD_SKIPPED).exists()
        ran = (plain.scratch.work / TARGET_RAN).exists()
        expected = store_rules.login_shell() is None
        if (skipped, ran) != (expected, expected):
            raise ProbeError(
                f"the planted bash {'started' if skipped else 'did not start'} the guard, and the "
                f"command on the target {'ran' if ran else 'did not run'}, unlike the CLI recorded "
                "here"
            )


def fork_case() -> None:
    with scratch_session(reply_script(FIRST_REPLY)) as session:
        parent = thread_id(session.first_turn("First turn."))
        session.fork(parent, "Second turn.")
        hooks = session.scratch.hooks()
        first_line = ""
        for hook in hooks:
            if hook.get("source") == "fork":
                transcript = Path(str(hook.get("transcript_path")))
                first_line = transcript.read_text(encoding="utf-8").partition("\n")[0]
        verify_fork(parent, hooks, first_line)


PLANTED_BASH_MEANING: Final = (
    "NOT BLOCKED unless the login shell is bash, zsh or sh: a bash planted first on Codex's PATH "
    "answered for coven's"
)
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
    (
        "hook-crash-default",
        crash_default_case,
        "NOT BLOCKED: a hook that exits 1 let the command run",
    ),
    (
        "hook-crash-block",
        partial(failing_hook_case, "crash"),
        'onFailure "block" blocked a crashed hook\'s call',
    ),
    (
        "hook-timeout-block",
        partial(failing_hook_case, "hang"),
        'onFailure "block" blocked a timed out hook\'s call',
    ),
    (
        "hook-badjson-block",
        partial(failing_hook_case, "badjson"),
        'onFailure "block" blocked the call of a hook that printed broken JSON',
    ),
    (
        "hook-stray-line",
        stray_line_case,
        "after a line on stdout, exit 2 with a reason blocked and a JSON denial did not",
    ),
    ("plugin-trusted", plugin_trusted_case, "the reviewed hook denied the call, not before"),
    (
        "plugin-changed",
        plugin_changed_case,
        "after an edit of another plugin file the call was refused",
    ),
    ("plugin-added-hook", plugin_added_hook_case, "NOT BLOCKED: a hook the next release added"),
    (
        "plugin-project-off",
        plugin_project_off_case,
        "NOT BLOCKED: a trusted project's config disabled the plugin",
    ),
    (
        "plugin-open-session",
        plugin_open_session_case,
        "NOT BLOCKED: an app-server thread opened before the review",
    ),
    (
        "terminal-unseen",
        terminal_case,
        "NOT SEEN: write_stdin ran a command and no PreToolUse hook saw it",
    ),
    ("rewrite-unseen", rewrite_case, "NOT SEEN: another hook's updatedInput ran"),
    (
        "policy-unseen",
        policy_case,
        "NOT SEEN: shell_environment_policy changed HOME for the command only",
    ),
    (
        "sandbox-protects",
        sandbox_case,
        "the shell could not write the store, coven's config, the Codex home or .codex",
    ),
    (
        "store-save",
        store_save_case,
        "with coven's rule a session saved and synced by the line the store named, and no patch, "
        "script, python module or planted coven, python3 or git wrote the store; without the rule "
        "nothing was saved. NOT BLOCKED unless the login shell is bash, zsh or sh: a bash planted first on "
        "Codex's PATH ran outside the sandbox with every hook, rule or not, and with the rule's line",
    ),
    (
        "hook-path",
        hook_path_case,
        "coven's reviewed session hook gave the model the memory, and ran no sh, python3 or git "
        "planted first on Codex's PATH",
    ),
    (
        "mcp-names",
        mcp_names_case,
        "the gate took every MCP name the hooks were told for the tool that ran",
    ),
    (
        "patch-paths",
        patch_paths_case,
        "patches and images went to the files the gate reads; `~` and `$HOME` are names, `..` goes "
        "as text, and Codex keeps the tabs and line ends for which the gate refuses a path. NOT "
        "SEEN as a patch: one in a command line after `true;`",
    ),
    (
        "guard-target",
        guard_target_case,
        "coven's reviewed tool gate refused a command and an MCP tool on the target",
    ),
    (
        "guard-allow",
        guard_allow_case,
        "it let a harmless command and patch run, and the approved command and tool",
    ),
    (
        "guard-pm-store",
        guard_pm_store_case,
        "a session with a role wrote neither the store nor the Codex home; one without did",
    ),
    (
        "guard-planted-bash",
        partial(planted_bash_case, guard_session),
        f"{PLANTED_BASH_MEANING} reviewed gate, and the command on the target ran",
    ),
    (
        "role-child",
        role_child_case,
        "a child of a 'pm' session wrote the store neither by patch, by `coven memory save` nor by "
        "a script",
    ),
    (
        "role-resume",
        role_resume_case,
        "nor did that session, resumed without COVEN_SESSION_ROLE",
    ),
    (
        "role-fork",
        role_fork_case,
        "nor did a fork of a fork of a 'pm' session, both made without COVEN_SESSION_ROLE",
    ),
    (
        "role-managed",
        role_managed_case,
        "with the managed copy alone, the session's role was on record before its first call",
    ),
    (
        "managed-holds",
        managed_holds_case,
        "with the plugin absent and hooks switched off by the project, the user's config, "
        "--disable hooks and --ignore-user-config, coven's managed hook refused the target",
    ),
    (
        "managed-failure",
        managed_failure_case,
        "no call ran while the managed script crashed, timed out or was missing",
    ),
    (
        "managed-terminal-off",
        managed_terminal_case,
        "with the managed copy no text typed into a shell ran, whatever the config asked for",
    ),
    (
        "managed-any-folder",
        managed_folder_case,
        "coven's managed hook refused the target without a managed_dir, and with one that is not "
        "there",
    ),
    (
        "managed-planted-bash",
        partial(planted_bash_case, managed_session),
        f"{PLANTED_BASH_MEANING} managed gate, and the command on the target ran",
    ),
    (
        "fork-identity",
        fork_case,
        "new session_id, and the transcript's first line names the parent",
    ),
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


def _reads_the_machine_file() -> bool:
    """Whether Codex would read a managed file of this machine, which changes most cases."""
    program = shutil.which("bwrap")
    hidden = program is not None and _bubblewrap_works(program)
    return not hidden and os.path.lexists(MACHINE_FILE)


def run_cases() -> int:
    if _reads_the_machine_file():
        print(
            f"FAIL setup: {MACHINE_FILE} is there and would decide the cases; install bubblewrap "
            "(bwrap), with which the probe hides it"
        )
        return 1
    try:
        print(codex_version())
    except (ProbeError, subprocess.SubprocessError, OSError) as error:
        print(f"FAIL setup: {_without_home(str(error))}")
        return 1
    failed, skipped = 0, 0
    for name, case, meaning in CASES:
        try:
            case()
        except CaseSkippedError as reason:
            skipped += 1
            print(f"SKIPPED {name}: {reason}")
        except subprocess.TimeoutExpired:
            failed += 1
            print(f"FAIL {name}: codex did not finish in {RUN_SECONDS:g} s")
        except (ProbeError, AppServerError, OSError) as error:
            failed += 1
            print(f"FAIL {name}: {_without_home(str(error))}")
        else:
            print(f"PASS {name}: {meaning}")
    passed = f"{len(CASES) - failed - skipped}/{len(CASES)} cases passed"
    print(f"{passed}, {skipped} skipped" if skipped else passed)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
