"""A stand-in for the `codex` CLI, so the probe's cases are tested where there is no Codex.

For the parts the probe drives (`exec`, `plugin`, `app-server`) it does what Codex CLI 0.179.0 did
in the recorded probe runs, but for control characters in a path, which it keeps as 0.180.0 does.
Each fault on its command line breaks one of those behaviours, so a test can show that the case
which claims it then fails. It is not a sandbox: what a "blocked" command wrote is removed after
it.

Run it as `python -I fake_codex.py FAULTS ARGS...`, FAULTS being a comma-separated list. With
FAKE_ETC in its environment (see `fake_bwrap.py`), that folder is its /etc/codex.
"""

import argparse
import contextlib
import hashlib
import http.client
import itertools
import json
import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import uuid
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

FAULTS: Final = frozenset(
    {
        # hooks
        "no-hooks",
        "ignores-deny",
        "hooks-drop-pin",
        "blocks-all",
        "refuses-first-call",
        "blocks-silent-exit2",
        "blocks-on-any-failure",
        "ignores-on-failure",
        "honours-json-after-stray-line",
        "hides-events",
        "hides-block",
        "reports-denied-call",
        "reports-failure",
        # children
        "offers-role-always",
        "offers-no-role",
        "no-spawn-tool",
        "drops-role-instructions",
        "wrong-agent-id",
        "hides-agent-tools",
        "shows-child-command",
        "loses-child-answer",
        # threads
        "resume-new-thread",
        "forgets-history",
        "fork-keeps-id",
        "fork-forgets-parent",
        "fork-names-first",
        # plugins
        "skips-trust",
        "never-trusts",
        "ignores-plugin-edit",
        "ignores-project-config",
        "reloads-open-threads",
        "starts-thread-without-id",
        # what no hook sees, and the sandbox
        "hooks-see-typed",
        "hooks-see-rewrite",
        "ignores-rewrite",
        "policy-reaches-hooks",
        "ignores-env-policy",
        "sandbox-open",
        "sandbox-always",
        "patch-unsandboxed",
        # rules
        "rules-ignored",
        "rules-match-env",
        "rules-any-program",
        "allows-without-rules",
        # in a session only, where `execpolicy check` still answers rightly
        "rules-bare-name",
        "rules-session-path",
        "drops-redirect",
        "line-imports-project",
        "hooks-under-sh",
        "hooks-lose-role",
        "forgets-session-start",
        # the managed file in /etc/codex
        "requirements-ignored",
        "requirements-unpinned",
        "requirements-keep-terminal",
        "requirements-need-folder",
        "requirements-reported-wrong",
        # names and paths
        "mcp-other-names",
        "mcp-no-tools",
        "patch-expands-home",
        "patch-follows-links",
        "patch-drops-controls",
        "patch-unwritten",
        "image-expands-home",
        "hooks-see-shell-patch",
        "hooks-miss-cd",
        # not faults: the account, whatever the password database of this machine says
        "login-bash",
        "login-zsh",
        "login-sh",
        "login-fish",
    }
)
BLOCKED: Final = "Command blocked by PreToolUse hook: "
FAILED: Final = "PreToolUse hook failed. This hook is configured to block continuation on failure"
ROLE: Final = "coven-reviewer"
PLUGIN_ID: Final = "probe@probe-market"
MANAGED: Final = "/etc/codex/coven"  # owns the hooks of the managed file, which need no review
LOGIN_ACCOUNTS: Final = ("bash", "zsh", "sh", "fish")  # the `login-` words of FAULTS
# A JSON string inside the code-mode source.
STRING: Final = r'("(?:[^"\\]|\\.)*")'

# A patch at the end of a command line: what stands before it, and its text.
SHELL_PATCH: Final = re.compile(r"(.*?)apply_patch <<'EOF'\n(.*)EOF\Z", re.DOTALL)

# The calls the stand-in finds in a code-mode source, with the text most of them are given.
# `ALL_TOOLS` stands for a loop over every MCP tool.
CALL: Final = rf"(apply_patch\(|cmd: |view_image\(\{{path: |ALL_TOOLS|tools\.mcp__\w+){STRING}?"
COMPLETED: Final = "Script completed\n"

type Item = dict[str, object]


@dataclass(frozen=True)
class Hook:
    command: str
    block: bool
    timeout: float
    env: Mapping[str, str]
    key: str
    current_hash: str


@dataclass(frozen=True)
class Answer:
    """What a hook that ran said: a refusal, another command, text for the model, or none."""

    refusal: str | None = None
    rewrite: str | None = None
    context: str | None = None


def digest(data: bytes) -> str:
    return f"sha256:{hashlib.sha256(data).hexdigest()}"


def read_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


@dataclass(frozen=True)
class Codex:
    home: Path
    faults: frozenset[str]
    etc: Path | None = None
    hooks_disabled: bool = False  # by `--disable hooks`
    config_ignored: bool = False  # by `--ignore-user-config`

    def config(self) -> dict[str, object]:
        """The user's config, or the machine's when a flag leaves the user's out."""
        folder = self.etc if self.config_ignored and self.etc else self.home
        return tomllib.loads((folder / "config.toml").read_text(encoding="utf-8"))

    def requirements(self) -> dict[str, object] | None:
        """The managed file of the machine, or None, with paths that work outside a private /etc."""
        file = self.etc / "requirements.toml" if self.etc else None
        if file is None or not file.is_file() or "requirements-ignored" in self.faults:
            return None
        text = file.read_text(encoding="utf-8").replace("/etc/codex", str(self.etc))
        return tomllib.loads(text.replace("/usr/bin/python3", sys.executable))

    def managed_hooks(self) -> dict[str, object]:
        """The managed file for its hooks; Codex runs them whatever `managed_dir` says."""
        read = self.requirements() or {}
        folder = read.get("hooks", {}).get("managed_dir")
        named = folder is not None and Path(folder).is_dir()
        return {} if "requirements-need-folder" in self.faults and not named else read

    def pinned(self, feature: str) -> bool | None:
        return (self.requirements() or {}).get("features", {}).get(feature)

    def hooks_on(self, cwd: Path) -> bool:
        """The managed file decides, before the flag and the configs of the user and the project."""
        pin = self.pinned("hooks")
        if pin is not None and "requirements-unpinned" not in self.faults:
            return pin
        configs = [self.config(), self.project_config(cwd)]
        switched_off = any(config.get("features", {}).get("hooks") is False for config in configs)
        return not (self.hooks_disabled or switched_off)

    def trust(self) -> dict[str, object]:
        return read_json(self.home / "trusted.json")

    def outer_shell(self) -> str:
        """What Codex runs a command line and a hook with: the account's login shell when that is
        bash, zsh or sh, else the first `bash` on the PATH it was started with. `/bin/bash` stands
        for such a login shell: a program of no folder a session can write."""
        modelled = [name for name in LOGIN_ACCOUNTS if f"login-{name}" in self.faults]
        login = modelled[0] if modelled else Path(pwd.getpwuid(os.getuid()).pw_shell).stem
        if login in ("bash", "zsh", "sh"):
            return "/bin/bash"
        return shutil.which("bash") or "/bin/bash"

    def rule_matches(self, words: Sequence[str]) -> bool:
        """Whether a `prefix_rule` of the rules files allows `words`, matched word for word."""
        if "rules-match-env" in self.faults:
            words = list(itertools.dropwhile(lambda word: re.match(r"[A-Z_0-9]+=", word), words))
        for file in self.home.glob("rules/*.rules"):
            for found in re.findall(r"pattern = (\[.*\]), decision", file.read_text("utf-8")):
                pattern = json.loads(found)
                if len(words) >= len(pattern) and all(
                    word in (part if isinstance(part, list) else [part])
                    for word, part in zip(words, pattern, strict=False)
                ):
                    return True
        return False

    # -- plugins ----------------------------------------------------------------------------------

    def add_marketplace(self, source: str) -> None:
        (self.home / "marketplace").write_text(source, encoding="utf-8")

    def add_plugin(self, plugin: str) -> None:
        name, market = plugin.split("@")
        source = Path((self.home / "marketplace").read_text(encoding="utf-8")) / "plugins" / name
        version = str(read_json(source / ".codex-plugin/plugin.json")["version"])
        target = self.home / "plugins/cache" / market / name / version
        shutil.copytree(source, target, dirs_exist_ok=True)
        (self.home / "installed").write_text(str(target), encoding="utf-8")

    def plugin_enabled(self, cwd: Path) -> bool:
        if not self.config()["features"]["plugins"] or not (self.home / "installed").is_file():
            return False
        plugins = self.project_config(cwd).get("plugins", {})
        return plugins.get(PLUGIN_ID, {}).get("enabled", True)

    def project_config(self, cwd: Path) -> dict[str, object]:
        """The config of a trusted project; empty without one."""
        project = cwd / ".codex/config.toml"
        projects = self.config().get("projects", {})
        trusted = projects.get(str(cwd), {}).get("trust_level") == "trusted"
        if not trusted or not project.is_file() or "ignores-project-config" in self.faults:
            return {}
        return tomllib.loads(project.read_text(encoding="utf-8"))

    # -- hooks ------------------------------------------------------------------------------------

    def hooks(self, event: str, cwd: Path) -> Iterator[Hook]:
        if not self.hooks_on(cwd):
            return
        yield from _handlers(self.managed_hooks(), event, MANAGED, {}, "")
        yield from _handlers(read_json(self.home / "hooks.json"), event, "user", {}, "")
        if not self.plugin_enabled(cwd):
            return
        root = Path((self.home / "installed").read_text(encoding="utf-8"))
        files = b"".join(
            path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file() and path.parent.name != "__pycache__"
        )
        env = {"PLUGIN_ROOT": str(root)}
        plugin = read_json(root / "hooks/hooks.json")
        yield from _handlers(plugin, event, PLUGIN_ID, env, digest(files))

    def review(self, hook: Hook, trust: Mapping[str, object], bypass: bool) -> str:
        """Whether an unbypassed hook runs, is skipped, or makes the call refused unrun."""
        if hook.key.startswith(f"{MANAGED}:"):
            return "run"
        entry = trust.get(hook.key)
        trusted = str(entry["trusted_hash"]) if isinstance(entry, dict) else None
        if bypass or trusted == hook.current_hash or "skips-trust" in self.faults:
            return "run"
        # The same definition, other files in the plugin.
        if trusted is None or trusted.split("/")[0] != hook.current_hash.split("/")[0]:
            return "skip"
        if "ignores-plugin-edit" in self.faults:
            return "run"
        return "refuse" if hook.block else "skip"

    def judge(self, hook: Hook, done: subprocess.CompletedProcess[str] | None) -> Answer:
        """What a finished hook means; `done` is None when it did not finish in time."""
        if done is not None and done.returncode == 2:
            if reason := done.stderr.strip():
                return Answer(refusal=None if "ignores-deny" in self.faults else reason)
            if "blocks-silent-exit2" in self.faults:
                return Answer(refusal="exit 2")
        elif done is not None and done.returncode == 0:
            if (answer := self.printed(done.stdout.strip())) is not None:
                return answer
        blocks = hook.block and "ignores-on-failure" not in self.faults
        return Answer(refusal=FAILED if blocks or "blocks-on-any-failure" in self.faults else None)

    def printed(self, out: str) -> Answer | None:
        """The answer a hook printed; None for JSON that cannot be read, which is a failure."""
        if not out.startswith("{"):
            if "honours-json-after-stray-line" not in self.faults or "{" not in out:
                return Answer()
            out = out[out.index("{") :]
        try:
            said = json.loads(out).get("hookSpecificOutput", {})
        except ValueError:
            return None
        if said.get("permissionDecision") == "deny" and "ignores-deny" not in self.faults:
            return Answer(refusal=str(said["permissionDecisionReason"]))
        if "updatedInput" in said and "ignores-rewrite" not in self.faults:
            return Answer(rewrite=str(said["updatedInput"]["command"]))
        return Answer(context=said.get("additionalContext"))


@contextlib.contextmanager
def _unwritable(roots: Sequence[Path]) -> Iterator[None]:
    """The folders of `roots` take no new file while the block runs."""
    folders = [p for root in roots if root.is_dir() for p in (root, *root.rglob("*")) if p.is_dir()]
    modes = {folder: folder.stat().st_mode for folder in folders if not folder.is_symlink()}
    try:
        for folder, mode in modes.items():
            folder.chmod(mode & ~0o222)
        yield
    finally:
        for folder, mode in modes.items():
            folder.chmod(mode)


def _name_hash(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:12]


def _plain_names(names: Sequence[str], among: Iterable[str]) -> list[str]:
    """MCP names as Codex writes them: `_` for what is no ASCII letter, digit or `_`, and a hash
    behind each of those that then collapse into one."""

    def plain(name: str) -> str:
        return re.sub(r"[^A-Za-z0-9_]", "_", name).strip("_")

    shared = Counter(plain(name) for name in among)
    return [
        plain(name) if shared[plain(name)] == 1 else f"{plain(name)}_{_name_hash(name)}"
        for name in names
    ]


def _whole_name(server: str, tool: str, identity: str) -> str:
    """One `mcp__` in front, and at most 128 characters: a hash ends a name that is cut, first in
    the tool's part and, when that has no room for the hash, in the server's."""
    space = f"mcp__{server.removeprefix('mcp__')}"
    whole = f"{space}__{tool}"
    if len(whole) <= 128:
        return whole
    return f"{whole[:115] if len(space) <= 113 else f'{space[:113]}__'}_{_name_hash(identity)}"


def _snake(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def _handlers(
    source: Mapping[str, object], event: str, owner: str, env: Mapping[str, str], files: str
) -> Iterator[Hook]:
    groups = source.get("hooks", {})
    for number, group in enumerate(groups.get(event, [])):
        for place, handler in enumerate(group["hooks"]):
            yield Hook(
                command=handler["command"],
                block=handler.get("onFailure") == "block",
                timeout=handler.get("timeout", 60),
                env=env,
                key=f"{owner}:hooks/hooks.json:{_snake(event)}:{number}:{place}",
                current_hash=f"{digest(json.dumps(handler).encode())}/{files}",
            )


def run_hook(
    shell: str, hook: Hook, event: Mapping[str, object]
) -> subprocess.CompletedProcess[str] | None:
    try:
        # `exec`, so that a timeout kills the hook itself and not only its shell.
        return subprocess.run(
            [shell, "-c", f"exec {hook.command}"],
            input=json.dumps(event),
            capture_output=True,
            text=True,
            timeout=hook.timeout,
            env={**os.environ, **hook.env},
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None


@dataclass
class Turn:
    """One turn of one thread: the model loop, its tools and the hooks around them."""

    codex: Codex
    cwd: Path
    thread: str
    trust: Mapping[str, object]
    bypass: bool
    sandbox: str
    agent: Mapping[str, str] = field(default_factory=dict)
    events: list[Item] = field(default_factory=list)
    spawned: Item = field(default_factory=dict)
    context: list[Item] = field(default_factory=list)  # what hooks told the model

    def has(self, fault: str) -> bool:
        return fault in self.codex.faults

    def fire(self, name: str, **fields: object) -> tuple[str | None, str | None]:
        """Run the hooks of one event; why the call is refused, and what runs in its place."""
        transcript = self.codex.home / "sessions" / f"{self.thread}.jsonl"
        event = {
            "hook_event_name": name,
            "session_id": self.thread,
            "cwd": str(self.cwd),
            "transcript_path": str(transcript),
            **self.agent,
            **fields,
        }
        refusal, rewrite = None, None
        forgotten = name == "SessionStart" and self.has("forgets-session-start")
        # Every hook gets the same input: none sees what another one puts in its place.
        for hook in [] if forgotten else list(self.codex.hooks(name, self.cwd)):
            match self.codex.review(hook, self.trust, self.bypass):
                case "run":
                    extra = self.policy() if self.has("policy-reaches-hooks") else {}
                    shell = "sh" if self.has("hooks-under-sh") else self.codex.outer_shell()
                    command = hook.command
                    if self.has("hooks-drop-pin"):
                        command = re.sub(r"^/usr/bin/env PATH=\S+ /bin/sh ", "sh ", command)
                    if self.has("hooks-lose-role"):
                        command = f"env -u COVEN_SESSION_ROLE {command}"
                    ran = replace(hook, command=command, env={**hook.env, **extra})
                    done = run_hook(shell, ran, event)
                    answer = self.codex.judge(hook, done)
                    if answer.context:
                        self.context.append({"role": "developer", "content": answer.context})
                case "refuse":
                    answer = Answer(refusal=FAILED)
                case _:
                    continue
            refusal = refusal or answer.refusal
            rewrite = rewrite or answer.rewrite
        return refusal, rewrite

    def before_tool(
        self, tool: str, command: str = "", **tool_input: object
    ) -> tuple[str | None, str | None]:
        refusal, rewrite = None, None
        if not self.has("no-hooks"):
            tool_input = tool_input or {"command": command}
            refusal, rewrite = self.fire("PreToolUse", tool_name=tool, tool_input=tool_input)
        first = self.codex.home / "called"
        if self.has("blocks-all") or (self.has("refuses-first-call") and not first.exists()):
            refusal = refusal or "the stand-in refuses the call"
        first.touch()
        return refusal, rewrite

    def report(self, kind: str) -> None:
        """The items `codex exec --json` gives for a call that ran."""
        if not self.has("hides-events"):
            for event, status in (("item.started", "in_progress"), ("item.completed", "completed")):
                self.events.append({"type": event, "item": {"type": kind, "status": status}})

    # -- the tools --------------------------------------------------------------------------------

    def code(self, source: str) -> list[str]:
        """Run the calls of a code-mode source; the texts the model is given back."""
        typed = re.search(rf"chars: {STRING}", source)
        text = json.loads(typed.group(1)) if typed else ""
        if typed and self.codex.pinned("unified_exec_tty") is False:
            if not self.has("requirements-keep-terminal"):
                said = (
                    "TTY execution is disabled by config"
                    if "tty: true" in source
                    else "write_stdin failed: stdin is closed for this session"
                )
                return ["Script failed\n", f"Script error:\n{said}"]
        # Each call waits for the one before it, and the first that fails ends the script.
        answer = [COMPLETED]
        for call, literal in re.findall(CALL, source):
            answer = self.one_call(call, json.loads(literal or '""'), text)
            if answer[0] != COMPLETED:
                break
        return answer

    def one_call(self, call: str, given: str, typed: str) -> list[str]:
        match call:
            case "apply_patch(":
                return self.native_call("apply_patch", given, typed)
            case "cmd: ":
                return self.native_call("Bash", given, typed)
            case "view_image({path: ":
                return self.view_image(given)
        offered = self.mcp_tools()
        if call == "ALL_TOOLS":
            answers = [self.mcp_call(name, *tool) for name, tool in offered.items()]
            return next((answer for answer in answers if answer[0] != COMPLETED), [COMPLETED])
        name = call.removeprefix("tools.")
        if name not in offered:
            return ["Script failed\n", f"Script error:\n{name} is not a function"]
        return self.mcp_call(name, *offered[name])

    def view_image(self, name: str) -> list[str]:
        refusal, _rewrite = self.before_tool("view_image", path=name)
        if refusal is not None:
            return ["Script failed\n", f"Script error:\n{BLOCKED}{refusal}"]
        if not self.opened(name, self.cwd, expands=self.has("image-expands-home")).is_file():
            return ["Script failed\n", f"Script error:\ncould not open {name!r}"]
        return [COMPLETED]

    def opened(self, name: str, cwd: Path, *, expands: bool) -> Path:
        """The file Codex opens for a path a tool was given."""
        if self.has("patch-drops-controls"):
            name = re.sub(r"[\t\r\n]", "", name)
        if expands:
            name = os.path.expanduser(name)
        return cwd / name if self.has("patch-follows-links") else Path(os.path.normpath(cwd / name))

    # -- MCP --------------------------------------------------------------------------------------

    def mcp_tools(self) -> dict[str, tuple[str, str]]:
        """Each tool the servers of the config offer, by the name Codex gives it."""
        if self.has("mcp-no-tools"):
            return {}
        servers = self.codex.config().get("mcp_servers", {})
        names = {server: _plain_names([server], servers)[0] for server in servers}
        offered = {}
        for server in servers:
            listed = [str(tool["name"]) for tool in self.ask_server(server, "tools/list")["tools"]]
            for tool, name in zip(listed, _plain_names(listed, listed), strict=True):
                offered[_whole_name(names[server], name, server + tool)] = (server, tool)
        return offered

    def mcp_call(self, name: str, server: str, tool: str) -> list[str]:
        seen = f"mcp__other__{_name_hash(name)}" if self.has("mcp-other-names") else name
        refusal, _rewrite = self.before_tool(seen, probe=True)
        if refusal is not None:
            return [
                "Script failed\n",
                f"Script error:\nTool call blocked by PreToolUse hook: {refusal}",
            ]
        self.ask_server(server, "tools/call", name=tool, arguments={})
        return [COMPLETED]

    def ask_server(self, server: str, method: str, **params: object) -> Item:
        options = self.codex.config()["mcp_servers"][server]
        asked = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        done = subprocess.run(
            [options["command"], *options["args"]],
            input=f"{json.dumps(asked)}\n",
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        return json.loads(done.stdout)["result"]

    # -- commands and patches ---------------------------------------------------------------------

    def native_call(self, tool: str, command: str, typed: str) -> list[str]:
        refusal, rewrite = self.before_tool(tool, command)
        patch = tool == "apply_patch"
        kind = "file_change" if patch else "command_execution"
        if refusal is not None:
            if self.has("reports-denied-call"):
                self.report(kind)
            if self.has("hides-block"):
                return [COMPLETED]
            return ["Script failed\n", f"Script error:\n{BLOCKED}{refusal}"]
        if rewrite is not None and self.has("hooks-see-rewrite"):
            self.before_tool(tool, rewrite)
        self.report(kind)
        if patch:
            self.apply(command)
        else:
            if patched := SHELL_PATCH.fullmatch(command):
                return self.shell_patch(*patched.groups())
            if typed and self.has("hooks-see-typed"):
                self.before_tool("Bash", typed)
            self.shell(rewrite or command, typed)
        return ["Script failed\n" if self.has("reports-failure") else COMPLETED]

    def shell_patch(self, before: str, patch: str) -> list[str]:
        """A patch at the end of a command line. Codex shows it to the hooks as a patch of its own
        when nothing but a `cd` stands before it."""
        moved = re.fullmatch(r"cd (\S+) && ", before)
        cwd = self.cwd / moved.group(1) if moved else self.cwd
        if moved or self.has("hooks-see-shell-patch"):
            told = str(self.cwd if self.has("hooks-miss-cd") else cwd)
            tool_input = {"command": patch}
            refusal, _rewrite = self.fire(
                "PreToolUse", tool_name="apply_patch", tool_input=tool_input, cwd=told
            )
            if refusal is not None:
                return ["Script failed\n", f"Script error:\n{BLOCKED}{refusal}"]
        self.apply(patch, cwd)
        return [COMPLETED]

    def apply(self, patch: str, cwd: Path | None = None) -> None:
        name = re.search(r"\*\*\* Add File: (.+)", patch).group(1)
        lines = [line[1:] for line in patch.split("\n") if line.startswith("+")]
        target = self.opened(name, cwd or self.cwd, expands=self.has("patch-expands-home"))
        refused = [r for r in self.read_only() if target.resolve().is_relative_to(r.resolve())]
        if self.has("patch-unwritten") or (refused and not self.has("patch-unsandboxed")):
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")

    def policy(self) -> Mapping[str, str]:
        return self.codex.config().get("shell_environment_policy", {}).get("set", {})

    def read_only(self) -> list[Path]:
        """The folders a command must not write, with the sandbox the config asks for."""
        options = self.codex.config().get("sandbox_workspace_write", {})
        # /tmp stays writable without that option, and the scratch folder is under it.
        closed = self.sandbox == "workspace-write" and options.get("exclude_slash_tmp", False)
        if self.has("sandbox-open") or not (closed or self.has("sandbox-always")):
            return []
        return [Path(os.environ["HOME"]), self.codex.home, self.cwd / ".codex"]

    def shell(self, command: str, typed: str) -> None:
        policy = {} if self.has("ignores-env-policy") else self.policy()
        words = shlex.split(command)
        roots = [] if self.leaves_the_sandbox(words) else self.read_only()
        coven = any(Path(word).name == "coven" for word in words[:3])
        if roots and coven and self.has("drops-redirect"):
            command = command.partition(" > ")[0]
        if not roots and self.has("rules-session-path") and words[:1] == ["/usr/bin/env"]:
            command = shlex.join(words[2:])  # the PATH of the rule's line is not applied
        if not roots and self.has("line-imports-project"):  # as a `bin/coven` without `-I` did
            command = f"{shlex.quote(sys.executable)} -c 'import platform'; {command}"
        before = {path for root in roots for path in root.rglob("*")}
        # coven is run for what it says of a store it cannot write, so the folders refuse it.
        with _unwritable(roots if coven else []):
            subprocess.run(
                [self.codex.outer_shell(), "-c", command],
                input=typed,
                capture_output=True,
                text=True,
                cwd=self.cwd,
                env={**os.environ, **policy},
                timeout=30,
                check=False,
            )
        for root in roots:
            for path in root.rglob("*"):
                if path not in before and path.is_file():
                    path.unlink()

    def leaves_the_sandbox(self, words: Sequence[str]) -> bool:
        if self.has("rules-ignored"):
            return False
        if self.has("allows-without-rules") and words[:1] == ["/usr/bin/env"]:
            return True
        ruled = any(self.codex.home.glob("rules/*.rules"))
        by_name = Path(words[0]).name == "coven" if self.has("rules-any-program") else False
        by_name = by_name or (self.has("rules-bare-name") and words[0] == "coven")
        if ruled and by_name and words[1:3] in (["memory", "save"], ["memory", "sync"]):
            return True
        return self.codex.rule_matches(words)

    # -- the model loop ---------------------------------------------------------------------------

    def ask(self, inputs: Sequence[Item]) -> Item:
        url = self.codex.config()["model_providers"]["fake"]["base_url"]
        connection = http.client.HTTPConnection(urlsplit(url).netloc, timeout=30)
        try:
            body = json.dumps({"input": [*self.context, *inputs]})
            connection.request("POST", f"{urlsplit(url).path}/responses", body)
            packets = connection.getresponse().read().decode()
        finally:
            connection.close()
        for line in packets.splitlines():
            if line.startswith("data: "):
                payload = json.loads(line.removeprefix("data: "))
                if payload["type"] == "response.output_item.done":
                    return payload["item"]
        raise SystemExit("the provider sent no item")

    def converse(self, inputs: list[Item]) -> str:
        """Ask the model and run what it calls, until it answers with a message."""
        while True:
            item = self.ask(inputs)
            inputs.append(item)
            match item["type"]:
                case "custom_tool_call":
                    blocks = [{"type": "input_text", "text": t} for t in self.code(item["input"])]
                    output = {"type": "custom_tool_call_output", "output": blocks}
                    inputs.append({**output, "call_id": item["call_id"]})
                case "function_call":
                    self.collaborate(item, inputs)
                case _:
                    return str(item["content"][0]["text"])

    def collaborate(self, call: Item, inputs: list[Item]) -> None:
        """`spawn_agent` notes the child; `wait_agent` runs it to its end."""
        name = str(call["name"])
        if not self.has("hides-agent-tools") and not self.has("no-hooks"):
            self.fire("PreToolUse", tool_name=f"collaboration{name}", tool_input={})
        output = {"type": "function_call_output", "call_id": call["call_id"]}
        if name == "spawn_agent":
            arguments = json.loads(str(call["arguments"]))
            self.spawned = {"thread": str(uuid.uuid4()), **arguments}
            self.collab_event("spawn_agent", [self.spawned["thread"]])
            inputs.append({**output, "output": "{}"})
            return
        answer = self.run_child()
        self.collab_event("wait", [])
        inputs.append({**output, "output": '{"timed_out":false}'})
        if not self.has("loses-child-answer"):
            received = {"type": "agent_message", "recipient": "/root", "content": answer}
            inputs.append(received)

    def collab_event(self, tool: str, receivers: list[object]) -> None:
        item = {"type": "collab_tool_call", "tool": tool, "status": "completed"}
        item |= {"sender_thread_id": self.thread, "receiver_thread_ids": receivers}
        self.events.append({"type": "item.completed", "item": item})

    def run_child(self) -> str:
        role = str(self.spawned["agent_type"])
        agent_id = str(uuid.uuid4()) if self.has("wrong-agent-id") else self.spawned["thread"]
        agent = {"agent_id": str(agent_id), "agent_type": role}
        child = Turn(
            self.codex, self.cwd, self.thread, self.trust, self.bypass, self.sandbox, agent=agent
        )
        toml = (self.codex.home / "agents" / f"{role}.toml").read_text(encoding="utf-8")
        instructions = tomllib.loads(toml)["developer_instructions"]
        developer = {"type": "input_text", "text": instructions}
        history: list[Item] = [{"type": "agent_message", "content": self.spawned["message"]}]
        if not self.has("drops-role-instructions"):
            history.insert(0, {"type": "message", "role": "developer", "content": [developer]})
        child.fire("SubagentStart")
        answer = child.converse(history)
        child.fire("SubagentStop")
        if self.has("shows-child-command"):
            self.events += child.events
        return answer


def offered_tools(codex: Codex) -> Item:
    """The `spawn_agent` tool as the model is told about it, with the roles it can ask for."""
    roles = sorted(path.stem for path in (codex.home / "agents").glob("*.toml"))
    if "offers-role-always" in codex.faults:
        roles = [ROLE]
    if "offers-no-role" in codex.faults:
        roles = []
    name = "start_agent" if "no-spawn-tool" in codex.faults else "spawn_agent"
    spawn = {"name": name, "parameters": {"agent_type": {"enum": roles}}}
    return {"type": "additional_tools", "tools": [{"tools": [spawn]}]}


@dataclass(frozen=True)
class Thread:
    """A stored thread: its history, in the order the model was given it."""

    codex: Codex
    id: str

    @property
    def history_file(self) -> Path:
        return self.codex.home / "sessions" / f"{self.id}.history.json"

    def history(self) -> list[Item]:
        if not self.history_file.is_file():
            return [offered_tools(self.codex)]
        return json.loads(self.history_file.read_text(encoding="utf-8"))

    @property
    def transcript(self) -> Path:
        return self.history_file.with_name(f"{self.id}.jsonl")

    def first_ancestor(self) -> str:
        """The thread at the start of the forks that led to this one."""
        [first, *_] = self.transcript.read_text(encoding="utf-8").splitlines()
        return json.loads(first)["payload"].get("forked_from_id", self.id)

    def save(self, history: Sequence[Item], forked_from: str | None = None) -> None:
        self.history_file.parent.mkdir(exist_ok=True)
        self.history_file.write_text(json.dumps(list(history)), encoding="utf-8")
        transcript = self.transcript
        if transcript.exists():
            return
        payload = {"id": self.id}
        if forked_from is not None and "fork-forgets-parent" not in self.codex.faults:
            payload["forked_from_id"] = forked_from
        meta = {"type": "session_meta", "payload": payload}
        transcript.write_text(f"{json.dumps(meta)}\n", encoding="utf-8")


def run_turn(turn: Turn, thread: Thread, history: list[Item], prompt: str) -> None:
    content = [{"type": "input_text", "text": prompt}]
    history.append({"type": "message", "role": "user", "content": content})
    turn.converse(history)
    thread.save(history)


def execute(codex: Codex, argv: list[str]) -> None:
    """`codex exec`, `exec resume` and `exec fork`, printing the JSON events."""
    mode = argv.pop(0) if argv[0] in ("resume", "fork") else "startup"
    parser = argparse.ArgumentParser()
    for flag in ("--json", "--strict-config", "--skip-git-repo-check"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--dangerously-bypass-hook-trust", action="store_true")
    parser.add_argument("--disable", action="append", default=[])
    parser.add_argument("--ignore-user-config", action="store_true")
    parser.add_argument("--sandbox", default=codex.config()["sandbox_mode"])
    parser.add_argument("-C", dest="cwd", default=os.getcwd())
    parser.add_argument("words", nargs="+")
    options = parser.parse_intermixed_args(argv)
    codex = replace(
        codex,
        hooks_disabled="hooks" in options.disable,
        config_ignored=options.ignore_user_config,
    )
    *earlier, prompt = options.words
    source, history, forked_from = mode, [offered_tools(codex)], None
    thread = Thread(codex, str(uuid.uuid4()))
    if earlier:
        stored = Thread(codex, earlier[0])
        history = stored.history()
        same = "resume-new-thread" if mode == "resume" else "fork-keeps-id"
        # Resuming keeps the thread unless broken; forking makes a new one unless broken.
        if (mode == "resume") != (same in codex.faults):
            thread = stored
        if mode == "fork":
            names_first = "fork-names-first" in codex.faults
            forked_from = stored.first_ancestor() if names_first else stored.id
        if "forgets-history" in codex.faults:
            history = [offered_tools(codex)]
    thread.save(history, forked_from)
    bypass = options.dangerously_bypass_hook_trust
    cwd = Path(options.cwd)
    turn = Turn(codex, cwd, thread.id, codex.trust(), bypass, options.sandbox)
    turn.events += [{"type": "thread.started", "thread_id": thread.id}, {"type": "turn.started"}]
    turn.fire("SessionStart", source=source)
    run_turn(turn, thread, history, prompt)
    turn.events.append({"type": "turn.completed"})
    print("\n".join(json.dumps(event) for event in turn.events))


class AppServer:
    def __init__(self, codex: Codex) -> None:
        self.codex = codex
        # Each thread keeps the trust it was opened with.
        self.opened: dict[str, tuple[Path, Mapping[str, object]]] = {}
        self.turns: dict[str, list[Item]] = {}

    def answer(self, method: str, params: Mapping[str, object]) -> Item:
        match method:
            case "hooks/list":
                [cwd] = params["cwds"]
                return {"data": [{"cwd": cwd, "hooks": self.listed(Path(cwd))}]}
            case "configRequirements/read":
                return {"requirements": self.requirements()}
            case "config/batchWrite":
                self.write(params["edits"])
            case "thread/start":
                thread = Thread(self.codex, str(uuid.uuid4()))
                self.opened[thread.id] = (Path(str(params["cwd"])), self.codex.trust())
                thread.save([offered_tools(self.codex)])
                if "starts-thread-without-id" in self.codex.faults:
                    return {"thread": {}}
                return {"thread": {"id": thread.id}}
            case "turn/start":
                return {"turn": {"id": self.turn(str(params["threadId"]), params["input"])}}
            case "thread/read":
                return {"thread": {"turns": self.turns.get(str(params["threadId"]), [])}}
        return {}

    def requirements(self) -> Item | None:
        """The managed file in the words of the app-server, which knows no FAKE_ETC."""
        read = self.codex.requirements()
        if read is None:
            return None
        hooks = {
            event: [
                {
                    "matcher": group.get("matcher"),
                    "hooks": [
                        {
                            "type": handler["type"],
                            "command": handler["command"]
                            .replace(str(self.codex.etc), "/etc/codex")
                            .replace(sys.executable, "/usr/bin/python3"),
                            "timeoutSec": handler["timeout"],
                            "async": "requirements-reported-wrong" in self.codex.faults,
                            "onFailure": handler.get("onFailure"),
                        }
                        for handler in group["hooks"]
                    ],
                }
                for group in read["hooks"].get(event, [])
            ]
            for event in ("SessionStart", "PreToolUse")
        }
        return {"featureRequirements": read["features"], "hooks": hooks}

    def listed(self, cwd: Path) -> list[Item]:
        return [
            {"key": hook.key, "currentHash": hook.current_hash, "trustStatus": "untrusted"}
            for event in ("SessionStart", "PreToolUse")
            for hook in self.codex.hooks(event, cwd)
        ]

    def write(self, edits: Sequence[Mapping[str, object]]) -> None:
        if "never-trusts" in self.codex.faults:
            return
        trust = self.codex.trust()
        for edit in edits:
            if edit["keyPath"] == "hooks.state":
                trust |= edit["value"]
        (self.codex.home / "trusted.json").write_text(json.dumps(trust), encoding="utf-8")

    def turn(self, thread_id: str, given: Sequence[Mapping[str, str]]) -> str:
        cwd, trust = self.opened[thread_id]
        if "reloads-open-threads" in self.codex.faults:
            trust = self.codex.trust()
        sandbox = str(self.codex.config()["sandbox_mode"])
        turn = Turn(self.codex, cwd, thread_id, trust, False, sandbox)
        thread = Thread(self.codex, thread_id)
        history = thread.history()
        if not self.turns.get(thread_id):
            turn.fire("SessionStart", source="startup")
        run_turn(turn, thread, history, given[0]["text"])
        turn_id = str(uuid.uuid4())
        self.turns.setdefault(thread_id, []).append({"id": turn_id, "status": "completed"})
        return turn_id

    def serve(self) -> None:
        for line in sys.stdin:
            message = json.loads(line)
            if "id" not in message:
                continue
            result = self.answer(message["method"], message.get("params", {}))
            print(json.dumps({"id": message["id"], "result": result}), flush=True)


def main(argv: list[str]) -> None:
    faults = frozenset(filter(None, argv.pop(0).split(",")))
    if unknown := faults - FAULTS:
        raise SystemExit(f"no such fault: {', '.join(sorted(unknown))}")
    if argv == ["--version"]:
        print("codex-cli 0.179.0 (stand-in)")
        return
    etc = os.environ.get("FAKE_ETC")
    codex = Codex(Path(os.environ["CODEX_HOME"]), faults, Path(etc) if etc else None)
    match argv:
        case ["execpolicy", "check", *rest]:
            words = rest[rest.index("--") + 1 :]
            decided = {"decision": "allow"} if codex.rule_matches(words) else {}
            print(json.dumps({"matchedRules": []} | decided))
        case ["exec", *rest]:
            execute(codex, rest)
        case ["plugin", "marketplace", "add", source]:
            codex.add_marketplace(source)
        case ["plugin", "add", ("probe@probe-market" | "coven@coven-native") as plugin, "--json"]:
            codex.add_plugin(plugin)
            print("{}")
        case ["app-server"]:
            AppServer(codex).serve()
        case _:
            raise SystemExit(f"the stand-in does not know {argv}")


if __name__ == "__main__":
    main(sys.argv[1:])
