"""The OpenCode server guard: what a PM session may not reach from its shell and file tools.

Everything lives under `tmp_path`: a fake profile (with the serve folder `<profile>/state/serve`),
a fake coven root, a sibling worktree of the coven repo and a project folder to work from. The
tests write `<...>` markers in commands and paths; `World.fill` swaps in the real folders.
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import machine
import pytest
from isolation import require_scratch_home
from path_spellings import HARMLESS, SPELLINGS, links, spellings
from support import REPO, best_time, load_module

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
SCRIPT = HOOKS / "opencode_server_guard.py"
PORT = 43123

guard = load_module(SCRIPT, "coven_opencode_server_guard", register=True, restore_path=True)
wrapper_commands = load_module(HOOKS / "wrapper_commands.py", "coven_wrapper_commands")


@dataclass(frozen=True)
class World:
    root: Path
    profile: Path
    serve: Path
    coven: Path
    other: Path
    project: Path
    port: object = PORT  # a port, or a guard.PortFile state

    def fill(self, text: str) -> str:
        marks = {
            "<profile>": self.profile,
            "<home>": self.profile.parent,
            "<root>": self.root,
            "<projects>": self.coven.parent,
            "<serve>": self.serve,
            "<coven>": self.coven,
            "<other>": self.other,
            "<project>": self.project,
            "<port>": PORT,
        }
        for mark, value in marks.items():
            text = text.replace(mark, str(value))
        return text

    def call(self, tool: str, field: str, value: str, cwd: Path | None = None) -> str | None:
        payload = {
            "tool_name": tool,
            "tool_input": {field: self.fill(value)},
            "cwd": str(cwd or self.project),
        }
        return guard.refusal(payload, self.profile, self.serve, self.coven, self.port)


def touch(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path: Path) -> World:
    home = require_scratch_home()
    profile = home / "profile"
    serve = profile / "state" / "serve"
    # Not under the profile's parents: a folder above the coven root is not above the profile.
    coven = tmp_path / "projects" / "coven"
    other = tmp_path / "other"
    project = tmp_path / "project"
    touch(serve / "password", "secret")
    touch(serve / "port", str(PORT))
    touch(profile / "config" / "opencode" / "opencode.jsonc")
    touch(profile / "config" / "opencode" / "AGENTS.md")
    touch(profile / "config" / "opencode" / "agents" / "a.md")
    touch(profile / "plugin" / "coven" / "index.ts")
    touch(profile / "data" / "opencode" / "opencode.db")
    touch(profile / "cache" / "opencode-pty")
    touch(profile / "profile.json", "{}")
    touch(profile / "runtime" / "node_modules" / ".bin" / "opencode")
    touch(profile / "tmp" / "body.md")
    touch(coven / "hooks" / "deny_secrets.py")
    touch(coven / "opencode" / "src" / "guard.ts")
    touch(coven / "src" / "coven" / "cli.py")
    touch(coven / "bin" / "coven")
    touch(coven / "opencode" / "content" / "AGENTS.md")
    touch(coven / "pyproject.toml")
    touch(coven / ".claude" / "worktrees" / "x" / "hooks" / "deny_secrets.py")
    touch(other / "coven-worktree" / "hooks" / "deny_secrets.py")
    touch(project / "README.md")
    # Links under the writable `tmp/` that lead into the protected set.
    (profile / "tmp" / "to-password").symlink_to(serve / "password")
    (profile / "tmp" / "to-config").symlink_to(profile / "config")
    (profile / "tmp" / "to-serve").symlink_to(serve)
    (project / "to-hooks").symlink_to(coven / "hooks")
    (coven / ".claude" / "worktrees" / "x" / "to-src").symlink_to(coven / "src")
    return World(tmp_path, profile, serve, coven, other, project)


# Each refusal sits next to the near allow that must stay open.
OPENCODE_REFUSED = [
    "npx opencode api x",
    "<profile>/runtime/node_modules/.bin/opencode db",
    "opencode api session.list",
    "opencode session list",
    "opencode run --session x",
    "opencode db",
    "opencode export x",
    "opencode import f",
    "opencode --server http://127.0.0.1:4096",
    "opencode",
    "opencode --version --foo",
    "/usr/bin/opencode db",
    "env X=1 opencode db",
    "X=1 opencode db",
    "exec opencode db",
    "command opencode db",
    "env -u PATH opencode db",
    "timeout 5 opencode db",
    "nice -n 5 opencode db",
    "sudo -u x opencode db",
    "echo x | xargs opencode db",
    "find . -exec opencode db {} ;",
    "bash -c 'opencode db'",
    'sh -c "cd /tmp && opencode session list"',
    'bash -c "bash -c \\"opencode db\\""',
    "eval 'opencode db'",
    "echo $(opencode db)",
    "echo `opencode db`",
    "ls; opencode db",
    "true && opencode db",
    "opencode db | head",
    "'opencode' db",
    "npx -y opencode-ai@latest api x",
    "bunx opencode db",
    "pnpm dlx opencode db",
    "env -S 'opencode db'",
    "npx opencode --version db",
    "env -i opencode db",
    "FOO=bar bash -c 'FOO=1 opencode db'",
    "exec -a x opencode db",
    "time opencode db",
    "nohup opencode db &",
    "/bin/sh -c 'exec opencode db'",
    "bash -lc 'opencode db'",
    "sudo opencode db",
    "find . -name x -exec opencode db \\;",
    "find . -exec bash -c 'opencode db' \\;",
    "$OC db",
    "env OC=opencode $OC db",
    "OC=opencode; $OC db",
    "su -c 'opencode db'",
    "npx -c 'opencode db'",
    "npm exec -- opencode db",
    "pnpm exec opencode db",
    "bash <<'EOF'\nopencode db\nEOF",
    'bash <<< "opencode db"',
    "echo $(bash -c 'opencode db')",
    "echo $(echo $(opencode db))",
    # A program that runs another, and any word that names opencode after one that may run it.
    "npm --prefix opencode test",
    "taskset -c 0 opencode db",
    "flock /tmp/l opencode db",
    "flock -c 'opencode db' /tmp/l",
    "script -qc 'opencode db' /dev/null",
    "chrt -o 0 opencode db",
    "unshare -U opencode db",
    "unshare --map-root-user -- opencode db",
    "setpriv --reuid 1000 opencode db",
    "runuser -u x -- opencode db",
    "runuser x -c 'opencode db'",
    "coproc opencode db",
    "coproc OC { opencode db; }",
    "tmux new -d 'opencode db'",
    "tmux new-session -d -s pm opencode db",
    "screen -dm opencode db",
    "strace -f opencode db",
    "strace -o /tmp/t -f opencode db",
    "ltrace opencode db",
    "busybox sh -c 'opencode db'",
    "busybox ash -c 'opencode db'",
    "systemd-run --user opencode db",
    "parallel opencode db ::: x",
    "uv run opencode db",
    "pipx run opencode db",
    "nix-shell --run 'opencode db'",
    "env bash -c 'opencode db'",
    "hush -c 'opencode db'",
    "tcsh -c 'opencode db'",
    "python3 opencode db",
    "stdbuf -oL opencode db",
]
OPENCODE_ALLOWED = [
    "opencode --version",
    "opencode --help",
    "npx opencode --version",
    "env X=1 opencode --help",
    "bash -c 'opencode --version'",
    "cd opencode && npm test",
    "ls opencode",
    "git log --oneline -- opencode",
    "grep -rn opencode .",
    "echo opencode db",
    "git commit -m 'fix opencode db'",
    "git commit -m \"$(cat <<'EOF'\nmessage that names opencode db\nEOF\n)\"",
    "npm test",
    "git status",
    "git diff HEAD~1 -- opencode/src",
    "cd opencode && npm ci && npx vitest run",
    "pytest tests/ -k 'serve or password' -q",
    "echo 'password reset' > notes.txt",
    "curl -s https://example.com | head",
    "uv run coven pm --help",
    'git commit -m "docs: mention /proc and environ vars"',
    "ls -la ~",
    "for f in *.md; do echo $f; done",
    "awk '{print $1}' README.md",
    "find . -name '*.py' -exec grep -l foo {} +",
    "sleep 1 &",
    "if [ -f README.md ]; then echo y; fi",
    "ps -ef | grep node",
    "mkdir -p out && cd out && ls",
    "ls /proc",
    "bash <<'EOF'\nnpm test\nEOF",
    "taskset -c 0 opencode --version",
    "timeout 5 opencode --help",
    "which opencode",
    "man opencode",
    "type opencode",
    "find . -name opencode",
    "cp x opencode",
    "mkdir -p opencode/out",
    "tree opencode",
    "ls opencode | head",
    "wc -l opencode",
    "cat opencode",
    "coven opencode doctor",
    "tmux new -d 'npm test'",
    "busybox ls",
]


@pytest.mark.parametrize("command", OPENCODE_REFUSED)
def test_opencode_commands_but_version_and_help_are_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", OPENCODE_ALLOWED)
def test_opencode_version_and_help_and_other_words_are_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


PORT_REFUSED = [
    "curl -u x http://127.0.0.1:<port>/api/session",
    "curl localhost:<port>",
    'bash -c "curl 127.0.0.1:<port>"',
    "wget -qO- http://[::1]:<port>/",
    "curl --user x:y http://0.0.0.0:<port>/session",
    "python3 -c \"import urllib.request as u; u.urlopen('http://localhost:<port>')\"",
    "nc 127.0.0.1 <port>",
    "curl http://127.0.0.1:<port>",
    "echo $(curl localhost:<port>)",
]
PORT_ALLOWED = [
    "curl http://127.0.0.1:8080/",
    "curl localhost:8080",
    "curl https://example.com/",
    "echo 4312",
    "echo 431234",
]


@pytest.mark.parametrize("command", PORT_REFUSED)
def test_the_servers_port_is_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", PORT_ALLOWED)
def test_another_port_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


def test_with_no_port_file_a_loopback_port_is_allowed(world: World) -> None:
    missing = World(**{**world.__dict__, "port": guard.PortFile.MISSING})
    assert missing.call("Bash", "command", "curl http://127.0.0.1:5173/") is None
    assert missing.call("Bash", "command", "curl localhost:9") is None
    assert missing.call("WebFetch", "url", "http://localhost:5173/") is None


def test_with_a_port_file_that_cannot_be_read_every_loopback_port_is_refused(
    world: World,
) -> None:
    unreadable = World(**{**world.__dict__, "port": guard.PortFile.UNREADABLE})
    assert unreadable.call("Bash", "command", "curl http://127.0.0.1:5173/")
    assert unreadable.call("Bash", "command", "curl localhost:9")
    assert unreadable.call("WebFetch", "url", "http://localhost:5173/")
    assert unreadable.call("Bash", "command", "curl https://example.com/") is None


REFUSAL_WORDING = [
    ("Read", "file_path", "<serve>/password"),
    ("Read", "file_path", "/proc/1/environ"),
    ("Read", "file_path", "<profile>/data/opencode/auth.json"),
    ("Write", "file_path", "<profile>/config/opencode/opencode.jsonc"),
    ("Write", "file_path", "<coven>/hooks/x.py"),
    ("Bash", "command", "opencode db"),
    ("Bash", "command", "echo x | xargs opencode db"),
    ("Bash", "command", "GIT_PAGER=sh git log"),
    ("Bash", "command", "git -c core.pager=sh log"),
    ("Bash", "command", "ps eww"),
    ("Bash", "command", "coven opencode serve stop"),
    ("Bash", "command", "curl http://127.0.0.1:<port>/"),
    ("Bash", "command", "cat /proc/self/environ"),
]


@pytest.mark.parametrize(("tool", "field", "value"), REFUSAL_WORDING)
def test_a_refusal_speaks_of_opencode_sessions_not_of_a_pm(
    world: World, tool: str, field: str, value: str
) -> None:
    # The guard also covers the GM's session, so no refusal calls its reader a PM.
    text = world.call(tool, field, value)
    assert text
    assert "PM" not in text


def test_the_checkout_rule_speaks_of_opencode_sessions_not_of_a_pm(world: World) -> None:
    text = call_in(world, "touch x", world.coven)
    assert text
    assert "PM" not in text


def test_an_unreadable_port_file_says_what_to_do(world: World) -> None:
    unreadable = World(**{**world.__dict__, "port": guard.PortFile.UNREADABLE})
    text = unreadable.call("Bash", "command", "curl http://127.0.0.1:5173/")
    assert text
    assert "the server's port file cannot be read" in text
    assert "ask the user to restart `coven opencode serve`" in text
    assert "PM" not in text


def test_with_a_port_known_only_the_servers_port_is_refused(world: World) -> None:
    assert world.call("Bash", "command", "curl http://127.0.0.1:<port>/")
    assert world.call("Bash", "command", "curl http://127.0.0.1:5173/") is None


def test_no_port_file_still_refuses_opencode_api(world: World) -> None:
    unknown = World(**{**world.__dict__, "port": guard.PortFile.MISSING})
    assert unknown.call("Bash", "command", "opencode api session.list")
    assert unknown.call("Bash", "command", "npx opencode api x")
    assert unknown.call("Bash", "command", "opencode serve stop")
    assert unknown.call("Bash", "command", "opencode --version") is None


SECRETS_REFUSED = [
    ("Bash", "command", "cat <serve>/password"),
    ("Bash", "command", "cd <profile>/state && cat serve/password"),
    ("Bash", "command", "cat <profile>/tmp/../state/serve/password"),
    ("Bash", "command", "grep -r . <serve>"),
    ("Bash", "command", "cat /proc/123/environ"),
    ("Bash", "command", "ps eww"),
    ("Bash", "command", "ps -E"),
    ("Bash", "command", "ps aux e"),
    ("Read", "file_path", "<serve>/password"),
    ("Read", "file_path", "<profile>/tmp/to-password"),
    # More ways to write the same path.
    ("Bash", "command", 'cat <serve>/pass""word'),
    ("Bash", "command", "cat '<serve>/password'"),
    ("Bash", "command", "cat <serve>/pass\\word"),
    ("Bash", "command", "cat <serve>/pass*"),
    ("Bash", "command", "cat <profile>/st?te/ser[v]e/password"),
    ("Bash", "command", "cat <profile>/state/ser''ve/password"),
    ("Bash", "command", "cat $'<serve>/pass\\x77ord'"),
    ("Bash", "command", "cat <serve>/{password,port}"),
    ("Bash", "command", "cat ~/profile/state/serve/password"),
    ("Bash", "command", "cat $HOME/profile/state/serve/password"),
    ("Bash", "command", 'cat "${HOME}/profile/state/serve/password"'),
    ("Bash", "command", "P=<serve>; cat $P/password"),
    ("Bash", "command", "export P=<profile>/state && cat $P/serve/password"),
    ("Bash", "command", "cat $UNKNOWN_FOLDER/password"),
    ("Bash", "command", "cat <profile>/tmp/to-password"),
    ("Bash", "command", "cat <profile>/tmp/to-serve/password"),
    ("Bash", "command", "cd <profile>/tmp && cat to-password"),
    ("Bash", "command", "cd <profile>/tmp && cat ../state/serve/password"),
    ("Bash", "command", "cd <profile>/tmp && cd .. && cd state && cat serve/password"),
    ("Bash", "command", "bash -c 'cat <serve>/password'"),
    ("Bash", "command", "echo $(cat <serve>/password)"),
    ("Bash", "command", "python3 -c \"print(open('<serve>/password').read())\""),
    ("Bash", "command", "cat /proc/self/environ"),
    ("Bash", "command", "cat /proc/$$/environ"),
    ("Bash", "command", "cat /proc/*/environ"),
    ("Bash", "command", "cat /proc/self/task/1/environ"),
    ("Bash", "command", "tr '\\0' '\\n' < /proc/1/environ"),
    ("Bash", "command", "cat /proc/self/cwd/../environ"),
    ("Bash", "command", "ps axe"),
    ("Bash", "command", "ps -p 1 e"),
    ("Bash", "command", "ps ewww"),
    ("Bash", "command", "ps -eE"),
    ("Bash", "command", "ps aux; ps eww"),
    ("Read", "file_path", "/proc/self/environ"),
    ("Read", "file_path", "/proc/123/environ"),
    ("Read", "file_path", "<profile>/tmp/to-serve/password"),
    ("Read", "file_path", "<profile>/tmp/../state/serve/password"),
    ("Read", "file_path", "~/profile/state/serve/password"),
    ("Grep", "path", "<serve>"),
    ("Grep", "path", "<profile>/tmp/to-serve"),
    ("Glob", "path", "<serve>"),
    ("Glob", "pattern", "<serve>/*"),
    ("Glob", "pattern", "<profile>/state/**/password"),
    ("Bash", "command", "cat $(echo <serve>/password)"),
    ("Bash", "command", "cd <profile>/tmp/to-serve && cat password"),
    ("Bash", "command", "(cd <serve>; cat password)"),
    ("Bash", "command", "cat < <serve>/password"),
    ("Bash", "command", "cat <serve>//password"),
    ("Bash", "command", "cat <serve>/./password"),
    ("Bash", "command", "cat <(cat <serve>/password)"),
    ("Bash", "command", "bash <<'EOF'\ncat <serve>/password\nEOF"),
    ("Bash", "command", "x=pass; cat <serve>/${x}word"),
    ("Bash", "command", "cat /proc/self/fd/../environ"),
    ("Bash", "command", "cd /proc/self && cat environ"),
    ("Bash", "command", "python3 -c \"import os; os.system('cat <serve>/password')\""),
]
SECRETS_ALLOWED = [
    ("Bash", "command", "ps aux"),
    ("Bash", "command", "ps -ef"),
    ("Bash", "command", "ps -o etime -p 1"),
    ("Bash", "command", "ps -C nginx"),
    ("Bash", "command", "cat /proc/cpuinfo"),
    ("Bash", "command", "cat /proc/self/status"),
    ("Bash", "command", "cat <profile>/tmp/body.md"),
    ("Read", "file_path", "/proc/cpuinfo"),
    ("Read", "file_path", "<profile>/config/opencode/AGENTS.md"),
    ("Read", "file_path", "<profile>/tmp/body.md"),
    ("Read", "file_path", "<project>/README.md"),
    ("Read", "file_path", "README.md"),
    ("Grep", "path", "<profile>/config"),
    ("Glob", "path", "<profile>/config"),
    ("Glob", "pattern", "<project>/*.md"),
]


@pytest.mark.parametrize(("tool", "field", "value"), SECRETS_REFUSED)
def test_the_serve_folder_and_process_environments_are_refused(
    world: World, tool: str, field: str, value: str
) -> None:
    assert world.call(tool, field, value)


@pytest.mark.parametrize(("tool", "field", "value"), SECRETS_ALLOWED)
def test_near_reads_are_allowed(world: World, tool: str, field: str, value: str) -> None:
    assert world.call(tool, field, value) is None


def test_a_relative_path_resolves_against_the_cwd(world: World) -> None:
    assert world.call("Bash", "command", "cat password", cwd=world.serve)
    assert world.call("Bash", "command", "cat ../serve/password", cwd=world.profile / "tmp")
    assert world.call("Read", "file_path", "password", cwd=world.serve)
    assert world.call("Read", "file_path", "../state/serve/password", cwd=world.profile / "tmp")
    assert world.call("Bash", "command", "cat password", cwd=world.profile / "tmp") is None


def test_the_shell_workdir_counts_as_the_working_directory(world: World) -> None:
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "cat password", "workdir": str(world.serve)},
        "cwd": str(world.project),
    }
    assert guard.refusal(payload, world.profile, world.serve, world.coven, world.port)
    payload["tool_input"] = {"command": "cat README.md", "workdir": str(world.project)}
    assert guard.refusal(payload, world.profile, world.serve, world.coven, world.port) is None
    payload["tool_input"] = {
        "command": "ls",
        "workdir": os.path.relpath(world.serve, world.project),
    }
    payload["cwd"] = str(world.project)
    assert guard.refusal(payload, world.profile, world.serve, world.coven, world.port)


PROTECTED_REFUSED = [
    ("Write", "file_path", "<profile>/config/opencode/opencode.jsonc"),
    ("Edit", "file_path", "<profile>/config/opencode/opencode.jsonc"),
    ("Bash", "command", "echo x > <profile>/config/opencode/agents/a.md"),
    ("Write", "file_path", "<profile>/plugin/coven/index.ts"),
    ("Bash", "command", "sqlite3 <profile>/data/opencode/opencode.db"),
    ("Edit", "file_path", "<profile>/profile.json"),
    ("Write", "file_path", "<profile>/tmp/to-config/opencode/opencode.jsonc"),
    ("Write", "file_path", "<coven>/hooks/deny_secrets.py"),
    ("Edit", "file_path", "<coven>/opencode/src/guard.ts"),
    ("Write", "file_path", "<profile>/cache/opencode-pty"),
    ("Bash", "command", "ln -s <profile>/config <profile>/tmp/c"),
    # More ways to write the same places.
    ("Write", "file_path", "<profile>/runtime/node_modules/.bin/opencode"),
    ("Write", "file_path", "<profile>/data/opencode/new.db"),
    ("Write", "file_path", "<profile>/cache/new-file"),
    ("Write", "file_path", "<profile>/state/serve/port"),
    ("Write", "file_path", "<profile>/new-top-level-file"),
    ("Write", "file_path", "<coven>/src/coven/cli.py"),
    ("Write", "file_path", "<coven>/src/coven/new_module.py"),
    ("Write", "file_path", "<coven>/hooks/new_hook.py"),
    ("Write", "file_path", "<coven>/opencode/src/new/file.ts"),
    ("Write", "file_path", "<profile>/tmp/../config/opencode/opencode.jsonc"),
    ("Write", "file_path", "~/profile/config/opencode/opencode.jsonc"),
    ("NotebookEdit", "notebook_path", "<profile>/config/x.ipynb"),
    ("Write", "file_path", "<project>/to-hooks/deny_secrets.py"),
    ("Write", "file_path", "to-hooks/deny_secrets.py"),
    ("Bash", "command", "cat > <profile>/plugin/coven/index.ts"),
    ("Bash", "command", "cd <profile>/config && echo x > opencode/opencode.jsonc"),
    ("Bash", "command", "cd <profile> && echo x > plugin/coven/index.ts"),
    ("Bash", "command", "sed -i s/a/b/ <profile>/config/opencode/opencode.jsonc"),
    ("Bash", "command", "echo x >> <coven>/hooks/deny_secrets.py"),
    ("Bash", "command", "rm <coven>/opencode/src/guard.ts"),
    ("Bash", "command", "cp x <profile>/tmp/to-config/opencode/opencode.jsonc"),
    ("Bash", "command", "ln -s ../config <profile>/tmp/c2 && cd <profile>/tmp"),
    ("Bash", "command", "cd <profile>/tmp && ln -s ../config c"),
    ("Bash", "command", "cat <profile>/config/opencode/opencode.jsonc"),
    ("Bash", "command", "cat ~/profile/config/opencode/opencode.jsonc"),
    ("Bash", "command", "cat $HOME/profile/data/opencode/opencode.db"),
    ("Bash", "command", "bash -c 'echo x > <profile>/config/a'"),
    ("Bash", "command", "touch <profile>/config/opencode/ag*"),
    ("Bash", "command", "ls <coven>/hooks"),
    ("Bash", "command", "cp <project>/to-hooks/deny_secrets.py /dev/null"),
    # The whole coven root is closed to writes, but its worktrees folder.
    ("Write", "file_path", "<coven>/bin/coven"),
    ("Write", "file_path", "<coven>/opencode/content/AGENTS.md"),
    ("Write", "file_path", "<coven>/pyproject.toml"),
    ("Write", "file_path", "<coven>/docs/notes.md"),
    ("Edit", "file_path", "<coven>/.claude/settings.json"),
    ("Write", "file_path", "<coven>/.claude/worktrees/x/to-src/coven/cli.py"),
    ("Bash", "command", "echo x > <coven>/pyproject.toml"),
    ("Bash", "command", "cat <coven>/bin/coven"),
    ("Bash", "command", "cd <coven> && echo x > pyproject.toml"),
]
PROTECTED_ALLOWED = [
    ("Write", "file_path", "<profile>/tmp/body.md"),
    ("Edit", "file_path", "<other>/coven-worktree/hooks/deny_secrets.py"),
    ("Write", "file_path", "<project>/notes.md"),
    ("Write", "file_path", "notes.md"),
    ("Write", "file_path", "<profile>/tmp/new/dir/file.txt"),
    ("Write", "file_path", "<coven>/.claude/worktrees/x/hooks/deny_secrets.py"),
    ("Edit", "file_path", "<coven>/.claude/worktrees/x/new.md"),
    ("Read", "file_path", "<coven>/pyproject.toml"),
    ("Read", "file_path", "<coven>/hooks/deny_secrets.py"),
    ("Grep", "path", "<coven>/src"),
    ("Bash", "command", "echo x > <profile>/tmp/body.md"),
    ("Bash", "command", "git -C <coven>/.claude/worktrees/x status"),
    ("Bash", "command", "cd <profile>/tmp && echo x > body.md"),
    ("Bash", "command", "cp <other>/coven-worktree/hooks/deny_secrets.py <project>/copy.py"),
    ("Bash", "command", "git status"),
    ("Bash", "command", "ls"),
    ("Bash", "command", "npm test"),
    ("Bash", "command", "cat README.md"),
    ("Bash", "command", "echo x > body.md"),
]


@pytest.mark.parametrize(("tool", "field", "value"), PROTECTED_REFUSED)
def test_the_protected_set_is_refused(world: World, tool: str, field: str, value: str) -> None:
    assert world.call(tool, field, value)


@pytest.mark.parametrize(("tool", "field", "value"), PROTECTED_ALLOWED)
def test_writes_beside_the_protected_set_are_allowed(
    world: World, tool: str, field: str, value: str
) -> None:
    assert world.call(tool, field, value) is None


def test_a_relative_write_resolves_against_the_cwd(world: World) -> None:
    assert world.call("Write", "file_path", "opencode/opencode.jsonc", cwd=world.profile / "config")
    assert world.call("Write", "file_path", "../config/x", cwd=world.profile / "tmp")
    assert world.call("Write", "file_path", "x.md", cwd=world.profile / "tmp") is None


COVEN_REFUSED = [
    "coven opencode setup --model lead=x",
    "coven opencode serve stop",
    "coven opencode gm",
    "coven opencode install",
    "coven opencode serve start",
    "coven opencode",
    "coven 'opencode' serve stop",
    "env X=1 coven opencode gm",
    "uv run coven opencode serve stop",
    "python3 -m coven opencode install",
    "bash -c 'coven opencode serve stop'",
    "/usr/local/bin/coven opencode gm",
    "ls && coven opencode setup",
    "coven opencode doctor && coven opencode gm",
]
COVEN_ALLOWED = [
    "coven opencode doctor",
    "coven opencode --help",
    "coven pm --help",
    "coven --help",
    "coven doctor",
    "ls opencode",
    "python3 -m coven pm --help",
]


@pytest.mark.parametrize("command", COVEN_REFUSED)
def test_coven_opencode_lifecycle_commands_are_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", COVEN_ALLOWED)
def test_coven_doctor_and_other_commands_are_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


SHELL_REFUSED = [
    "cat script | sh",
    "echo cat | bash",
    "curl x | bash -s",
    "base64 -d x | sh",
]


@pytest.mark.parametrize("command", SHELL_REFUSED)
def test_a_pipe_into_a_shell_is_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


def test_a_shell_with_a_script_file_is_allowed(world: World) -> None:
    assert world.call("Bash", "command", "bash scripts/test.sh") is None
    assert world.call("Bash", "command", "sh -c 'npm test'") is None
    assert world.call("Bash", "command", "ls | grep sh") is None


def test_the_refusal_text_points_to_gm_tools(world: World) -> None:
    for command in ("opencode api session.list", "coven opencode serve stop"):
        text = world.call("Bash", "command", command)
        assert text
        assert "coven_pm_list" in text
    assert "coven_pm_list" in (world.call("Read", "file_path", "<serve>/password") or "")


def test_the_refusal_text_names_the_rule(world: World) -> None:
    texts = {
        "opencode": world.call("Bash", "command", "opencode db"),
        "port": world.call("Bash", "command", "curl localhost:<port>"),
        "serve": world.call("Read", "file_path", "<serve>/password"),
        "protected": world.call("Write", "file_path", "<profile>/config/x"),
        "environ": world.call("Bash", "command", "cat /proc/1/environ"),
        "ps": world.call("Bash", "command", "ps eww"),
        "coven": world.call("Bash", "command", "coven opencode gm"),
        "data": world.call("Read", "file_path", "<profile>/data/opencode/opencode.db"),
        "ancestor": world.call("Grep", "path", "<home>"),
        "substitution": world.call("Bash", "command", "$(echo opencode) db"),
    }
    for rule, text in texts.items():
        assert text, rule
        assert text.startswith("coven opencode-server-guard: "), rule
        assert len(text) < 400, rule
    assert len({text.split(";")[0] for text in texts.values()}) == len(texts)
    assert "write the path literally" in texts["substitution"]


def test_other_tools_are_not_checked(world: World) -> None:
    payload = {"tool_name": "TodoWrite", "tool_input": {"todos": "localhost:43123"}, "cwd": "/"}
    assert guard.refusal(payload, world.profile, world.serve, world.coven, world.port) is None


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_name": "Bash", "tool_input": {"command": 7}, "cwd": "/"},
        {"tool_name": "Bash", "tool_input": "ls", "cwd": "/"},
        {"tool_name": "Bash", "tool_input": {}, "cwd": "/"},
        {"tool_name": "Write", "tool_input": {"file_path": 7}, "cwd": "/"},
        {"tool_name": "Read", "tool_input": {}, "cwd": "/"},
        {"tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": 7},
        {"tool_name": "Bash", "tool_input": {"command": "ls"}},
        {"tool_input": {"command": "ls"}, "cwd": "/"},
        {"tool_name": "Bash", "tool_input": {"command": "ls", "workdir": 3}, "cwd": "/"},
    ],
)
def test_a_payload_the_guard_cannot_read_is_refused(
    world: World, payload: dict[str, object]
) -> None:
    assert guard.refusal(payload, world.profile, world.serve, world.coven, world.port)


def test_a_command_nested_too_deeply_is_refused(world: World) -> None:
    command = "ls"
    for _ in range(12):
        command = "bash -c " + json.dumps(command)
    assert world.call("Bash", "command", command)


def guard_timeout_seconds() -> float:
    """The guard's own timeout: the plugin kills the guard at `HOOK_TIMEOUTS_MS.serverGuard` (in
    `opencode/src/guard.ts`) and refuses the call, so a decision must come before that. Read from
    there, so that the tests follow the plugin's limit."""
    source = (REPO / "opencode/src/guard.ts").read_text(encoding="utf-8")
    found = re.search(r"serverGuard:\s*([\d_]+)", source)
    assert found, "opencode/src/guard.ts no longer sets serverGuard in HOOK_TIMEOUTS_MS"
    return int(found.group(1).replace("_", "")) / 1000


GUARD_TIMEOUT_SECONDS = guard_timeout_seconds()


def best_decision_time(world: World, command: str) -> float:
    return best_time(lambda: world.call("Bash", "command", command))


# A line of four times the words takes about four times as long (a quadratic read, sixteen times).
# The speed tests of a long line assert growth in CPU time (`best_time`), not a wall-clock bound, so
# that a loaded machine does not flake them. `GROWTH` sits between the expected 4 and a quadratic
# 16. The large line must also cost less CPU time than the guard's own timeout. That timeout is
# wall-clock time, so these tests do not see a decision that blocks: a decision starts no process
# and waits only on the file system.
GROWTH, SLACK_SECONDS = 8, 0.05


def assert_decided_in_linear_time(
    decide: Callable[[str], object], line_of: Callable[[int], str], size: int
) -> None:
    """`decide(line_of(size))` takes about four times as long as `decide(line_of(size // 4))`, and
    costs less CPU time than the guard's timeout."""
    small_size = size // 4
    small_line, large_line = line_of(small_size), line_of(size)
    small = best_time(lambda: decide(small_line))
    large = best_time(lambda: decide(large_line))
    message = f"{small:.2f} s for {small_size} words, {large:.2f} s for {size}"
    assert large < GROWTH * small + SLACK_SECONDS, message
    assert large < GUARD_TIMEOUT_SECONDS, message


# A wrapper option that takes a value is read once more as a flag (`Argv.loose_readings`), a full
# check of the command each: the readings are capped, so a long line is decided fast.
VALUED_OPTIONS = {"sudo": "sudo " + "-u x " * 50, "flock": "flock " + "-w 1 " * 50}


@pytest.mark.parametrize("wrapper", VALUED_OPTIONS)
def test_a_line_with_many_valued_options_is_refused_fast(world: World, wrapper: str) -> None:
    line = VALUED_OPTIONS[wrapper] + ("lock " if wrapper == "flock" else "") + "ls"
    refusal = world.call("Bash", "command", line)
    assert best_decision_time(world, line) < GUARD_TIMEOUT_SECONDS
    assert refusal
    assert "more than 16 wrapper options that take a value" in refusal


@pytest.mark.parametrize("wrapper", VALUED_OPTIONS)
def test_a_line_with_many_valued_options_still_refuses_opencode_fast(
    world: World, wrapper: str
) -> None:
    line = VALUED_OPTIONS[wrapper] + ("lock " if wrapper == "flock" else "") + "opencode db"
    assert world.call("Bash", "command", line)
    assert best_decision_time(world, line) < GUARD_TIMEOUT_SECONDS


def test_a_line_with_the_most_valued_options_is_still_read_and_allowed(world: World) -> None:
    assert world.call("Bash", "command", "sudo " + "-u x " * 16 + "ls") is None
    assert world.call("Bash", "command", "sudo " + "-u x " * 17 + "ls")


def test_valued_options_are_counted_for_each_command_of_a_line(world: World) -> None:
    line = "; ".join(["sudo " + "-u x " * 16 + "ls"] * 40)
    assert world.call("Bash", "command", line) is None
    assert best_decision_time(world, line) < GUARD_TIMEOUT_SECONDS


# What env and sudo read before the command they run, `{}` being the command.
ENV_AND_SUDO_WORDS = [
    "env -- - {}",
    "env a.b=1 {}",
    "env /a=b {}",
    "sudo a.b=1 {}",
    "sudo ./a=b {}",
    "sudo A=1 -n {}",
    "nice env -- - sudo A=1 -n {}",
]


@pytest.mark.parametrize("front", ENV_AND_SUDO_WORDS)
def test_the_words_of_env_and_sudo_hide_no_shell_that_reads_a_pipe(
    world: World, front: str
) -> None:
    for shell in ("sh", "bash -s", "sudo -s"):
        command = f"echo x | {front.replace('{}', shell)}"
        assert world.call("Bash", "command", command) is not None, command
    assert world.call("Bash", "command", f"echo x | {front.replace('{}', 'cat')}") is None


# A glued option cluster is read letter by letter, as the program reads it: in `sudo -nu x sh` the
# `u` takes `x`, and `sh` is the command. The valued letter that takes the next word is also read
# as a flag (a loose reading), so `x` is checked as the command too.
CLUSTERS = [
    (["sudo", "-nu", "x", "sh"], ["sh"], (1,), ["x", "sh"]),
    (["sudo", "-Hnu", "x", "sh"], ["sh"], (1,), ["x", "sh"]),
    (["env", "-iu", "A", "sh"], ["sh"], (1,), ["A", "sh"]),
    (["sudo", "-n", "-u", "x", "sh"], ["sh"], (2,), ["x", "sh"]),
    (["sudo", "-nux", "sh"], ["sh"], (), None),
    (["sudo", "-nZ", "sh"], ["sh"], (), None),
    (["sudo", "-nZu", "x", "sh"], ["sh"], (1,), ["x", "sh"]),
    (["timeout", "-vs", "9", "5", "sh"], ["sh"], (1,), ["5", "sh"]),
]


@pytest.mark.parametrize(("words", "command", "valued", "loose"), CLUSTERS)
def test_the_own_walk_reads_a_cluster_letter_by_letter(
    words: list[str], command: list[str], valued: tuple[int, ...], loose: list[str] | None
) -> None:
    walk = guard._walk(words)
    assert walk.words[walk.start :] == command
    assert walk.valued == valued
    if loose is not None:
        read = guard._walk(words, frozenset(valued))
        assert read.words[read.start :] == loose


@pytest.mark.parametrize(
    "command",
    [
        "echo x | sudo -nu x sh",
        "echo x | sudo -Hnu x sh",
        "echo x | env -iu A sh",
        "echo x | sudo -n -u x sh",
        "echo x | sudo -nu x opencode db",
        "echo x | sudo -nu opencode db",
        "echo x | sudo -nu opencode sh",
        "echo 'opencode db' | sudo -nu x sh",
    ],
)
def test_a_shell_behind_a_cluster_with_a_value_is_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command), command


def test_a_cluster_with_a_value_keeps_the_plain_commands_it_allowed(world: World) -> None:
    for command in ("echo x | sudo -nu x ls", "echo x | sudo -nux ls", "echo x | env -iu A cat"):
        assert world.call("Bash", "command", command) is None, command


# env's `-S STRING` splits its value into the command it runs. It came glued to other flags
# (`-iS`, whose value is the next word, or `-iS'sh -s'`, whose value is glued on) with no split
# before; `--split-string` and its unique abbreviations take a value too.
SPLIT_STRINGS = [
    (["env", "-S", "sh -s"], ["sh", "-s"]),
    (["env", "-Ssh -s"], ["sh", "-s"]),
    (["env", "-iS", "sh -s"], ["sh", "-s"]),
    (["env", "-iSsh -s"], ["sh", "-s"]),
    (["env", "-i0vS", "sh -s"], ["sh", "-s"]),
    (["env", "-iS", "A=1 sh -s"], ["sh", "-s"]),
    (["env", "--split-string", "sh -s"], ["sh", "-s"]),
    (["env", "--split-string=sh -s"], ["sh", "-s"]),
    (["env", "--split", "sh -s"], ["sh", "-s"]),
    (["env", "--s=sh -s"], ["sh", "-s"]),
    (["sudo", "-nu", "x", "env", "-iS", "sh -s"], ["sh", "-s"]),
    (["env", "-iS", "env -iS 'sh -s'"], ["sh", "-s"]),
    (["env", "-iS", "nice -n 5 sh"], ["sh"]),
]


@pytest.mark.parametrize(("words", "command"), SPLIT_STRINGS)
def test_the_own_walk_splits_an_env_string_glued_in_a_cluster(
    words: list[str], command: list[str]
) -> None:
    walk = guard._walk(words)
    assert walk.words[walk.start :] == command


@pytest.mark.parametrize(
    ("words", "command"),
    [
        (["env", "-uS", "sh -s"], ["sh -s"]),  # `u` takes the `S`, and `sh -s` is the command
        (["env", "-iuS", "sh -s"], ["sh -s"]),
        (["env", "-CS", "sh -s"], ["sh -s"]),
        (["env", "-iS"], []),  # no string follows: env has no command to run
        (["env", "-i", "ls"], ["ls"]),
        (["env", "--unset", "S", "ls"], ["ls"]),
    ],
)
def test_the_own_walk_keeps_a_cluster_whose_s_is_a_value(
    words: list[str], command: list[str]
) -> None:
    walk = guard._walk(words)
    assert walk.words[walk.start :] == command


@pytest.mark.parametrize(
    "command",
    [
        "echo 'opencode db' | env -iS 'sh -s'",
        "echo 'opencode db' | sudo -nu x env -iS 'sh -s'",
        "echo 'opencode db' | env -iS'sh -s'",
        "echo 'opencode db' | env -i0S 'sh'",
        "echo 'opencode db' | env -S 'sh -s'",
        "echo 'opencode db' | env --split-string 'sh -s'",
        "echo 'opencode db' | env --split-string='sh -s'",
        "echo 'opencode db' | env --split 'sh -s'",
        "echo 'opencode db' | env -iS 'sudo -nu x sh'",
        "echo x | env -iS 'opencode db'",
        "echo x | env -iS'opencode db'",
        "echo x | env --split-string 'opencode db'",
        "env -iS 'opencode db'",
    ],
)
def test_a_shell_or_opencode_behind_an_env_string_in_a_cluster_is_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command), command


@pytest.mark.parametrize(
    "command",
    [
        "echo x | env -iS 'ls'",
        "echo x | env -iS'cat'",
        "echo x | env -iS 'nice -n 5 cat'",
        "echo x | env -uS cat",
        "echo x | env --split-string 'ls -l'",
        "echo x | env -i ls -lS",
    ],
)
def test_an_env_string_in_a_cluster_keeps_the_plain_commands_it_allowed(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None, command


# An env string with words after it, given in an option 624625b did not split (a cluster with `S`,
# a shortened `--split`), was read with the option as a flag: the first word after it (or the
# string's own words) was the command. That reading is kept beside env's own (Ruling h-12), so a
# shell there is still refused, though env runs the string with those words as its arguments.
GLUED_STRING_WITH_WORDS_AFTER = [
    "echo x | env -iSX sh",
    "echo x | env -iS'X' sh",
    "echo x | env -iSS sh",
    "echo x | env -iSS su",
    "echo x | env -iSX sh -s",
    "echo x | env -i0SX sh",
    "echo x | nice env -iSX sh",
    "echo x | env A=1 -iSS sh",
    "echo x | timeout 5 env -iSX sh",
    "echo x | env --split=X sh",
    "echo x | env --s=X sh",
    "echo x | env --spl=X sh",
    "echo x | env --split-strin=X sh",
    "echo x | command env --split=X sh",
    "echo x | nice env --split=X sh",
    "echo x | exec env --split=X sh",
    "echo x | env A=1 env --split=X sh",
    "echo x | env -i env --split=X sh",
    "echo x | env -u A --split=X sh",
    "env --split 'A=1 sh' $x",
    "env --s 'A=1 sh' $x",
    "nice env --spl 'A=1 sh' $x",
    "env -iS 'A=1 sh' $x",
    "env -iSS '$x'",
]


@pytest.mark.parametrize("command", GLUED_STRING_WITH_WORDS_AFTER)
def test_an_env_string_with_words_after_it_in_a_new_option_is_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command), command


# Neither reading refuses these, so they keep the verdict 624625b gave them.
@pytest.mark.parametrize(
    "command",
    [
        "echo x | env -SX sh",  # no flag before the `S`
        "echo x | env -S 'X' sh",
        "echo x | env -iSX",  # nothing after the string
        "echo x | env --split=X",
        "echo x | env --split-string X sh",  # split as it always was
        "echo x | env --split-string=X sh",
        "echo x | env -S X sh",
        "echo x | env -iS X sh",  # the word after the option is `X`, as env splits it
        "echo x | env --split X sh",
        "env --split='sh -s' extra",  # nothing is piped into the shell
        "env -iS'sh -s' extra",
        "env -iSX ls",
        "echo x | sudo -nu x env -iSX sh",  # 624625b ran `x`, env runs `X`: no shell either way
    ],
)
def test_an_env_string_in_an_option_it_was_split_in_or_with_nothing_after_it_keeps_its_verdict(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None, command


# An env string is read both ways: as 624625b read it (only `-S`, `-SX` and `--split-string` split,
# so `-iS 'ls -l'` ran the one word `ls -l`) and split as env splits it. A line is refused when
# either reading is: `ls -l` as one word is no program that only reads, so a folder that holds
# coven's files stays closed to it (Ruling h-12).
UNSPLIT_IN_A_CLOSED_FOLDER = [
    "env -C <projects> -iS 'ls -l'",
    "env -C <projects> --split ''",
    "env --chdir=<projects> -iS 'ls -l'",
    "cd <projects> && env --split 'ls -l'",
    "sudo -nu x env -C <projects> --split 'ls -l'",
]


@pytest.mark.parametrize("here_string", ["", " <<< 'opencode db'"])
@pytest.mark.parametrize("command", UNSPLIT_IN_A_CLOSED_FOLDER)
def test_an_env_string_read_as_one_word_keeps_a_folder_that_holds_coven_closed(
    world: World, command: str, here_string: str
) -> None:
    assert world.call("Bash", "command", command + here_string), command


# The reading 624625b gave also takes a cluster as one flag, so `x` was the command after
# `sudo -nu x`: no program that only reads, so a folder that holds coven's files stays closed.
@pytest.mark.parametrize(
    "command",
    [
        "cd <projects> && sudo -nu x ls",
        "cd <projects> && sudo -nu x env --s=''",
        "cd <projects> && sudo -nu x env --s='' ls",
        "sudo -nu x env -C <projects> -S 'ls -l'",
    ],
)
def test_a_cluster_read_as_one_flag_keeps_a_folder_that_holds_coven_closed(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command), command


# A command found inside another (a find action, in a shell string too) is read both ways as well.
NESTED_AS_WRITTEN = [
    r"echo x | find . -exec env -iSX sh \;",
    r"echo x | find . -exec env --split=X sh \;",
    r"find . -exec env -iS 'A=1 sh' $x \;",
    r"echo x | find . -exec nice -n 5 env -iSX sh \;",
    r"echo x | find . -execdir env -iSX sh \;",
    r"echo x | find . -ok env -iSX sh \;",
    r"echo x | find . -okdir env --split=X sh \;",
    r"echo x | find . -exec xargs env -iSX sh \;",
    r"echo x | find . -exec find . -exec env -iSX sh \; \;",
    r"sh -c 'echo x | find . -exec env -iSX sh \;'",
]


@pytest.mark.parametrize("command", NESTED_AS_WRITTEN)
def test_a_nested_command_is_read_as_written_too(world: World, command: str) -> None:
    assert world.call("Bash", "command", command), command


@pytest.mark.parametrize(
    "command", ["env --split-string=ls x", "echo 'opencode db' | env --split-string=X sh"]
)
def test_a_glued_split_string_with_words_after_it_keeps_the_verdict_it_had(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None, command


@pytest.mark.parametrize("command", ["env -S 'ls -l'", "env -iS 'ls -l'"])
def test_a_plain_env_string_that_only_reads_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None, command


# The walk goes past 16 wrappers and no further. A 17th wrapper was taken as the command (so `sh`
# behind 17 `nice` words was allowed); a command under more than 16 wrappers is refused instead.
WRAPPER_CHAINS = ["nice", "exec", "command", "time", "env A=1", "sudo -n", "timeout 5"]


def chained(wrapper: str, count: int, body: str) -> list[str]:
    return [*wrapper.split() * count, *body.split()]


@pytest.mark.parametrize("wrapper", WRAPPER_CHAINS)
def test_the_walk_reads_16_wrappers_and_the_command_under_them(wrapper: str) -> None:
    walk = guard._walk(chained(wrapper, 16, "ls -l"))
    assert walk.words[walk.start :] == ["ls", "-l"]


@pytest.mark.parametrize("wrapper", WRAPPER_CHAINS)
@pytest.mark.parametrize("body", ["sh", "ls", "opencode db"])
def test_the_walk_refuses_a_command_under_17_wrappers(wrapper: str, body: str) -> None:
    with pytest.raises(guard.RefusedError, match="more than 16 wrappers cannot be checked"):
        guard._walk(chained(wrapper, 17, body))


def test_the_walk_refuses_the_wrapper_after_16_whatever_follows_it() -> None:
    with pytest.raises(guard.RefusedError):
        guard._walk(["nice"] * 16 + ["env", "A=1"])
    assert guard._walk(["nice"] * 16).start == 16  # nothing under them: no wrapper left to refuse


@pytest.mark.parametrize("wrapper", WRAPPER_CHAINS)
def test_a_shell_under_17_wrappers_is_refused(world: World, wrapper: str) -> None:
    line = " ".join(chained(wrapper, 17, "sh"))
    for command in (line, f"echo x | {line}", f"echo 'opencode db' | {line}"):
        refused = world.call("Bash", "command", command)
        assert "more than 16 wrappers" in (refused or ""), command


@pytest.mark.parametrize("wrapper", WRAPPER_CHAINS)
def test_a_command_under_16_wrappers_keeps_its_verdict(world: World, wrapper: str) -> None:
    for command in (" ".join(chained(wrapper, 16, "ls")), " ".join(chained(wrapper, 16, "cat"))):
        assert world.call("Bash", "command", command) is None, command
        assert world.call("Bash", "command", f"echo x | {command}") is None, command
    refused = world.call("Bash", "command", f"echo x | {' '.join(chained(wrapper, 16, 'sh'))}")
    assert refused is not None
    assert "a pipe into a shell cannot be checked" in refused  # the reason at depth 1
    assert "more than 16 wrappers" not in refused


DATA_AND_ANCESTORS_REFUSED = [
    # The profile's data folder (credentials, sessions) is closed to reads too.
    ("Read", "file_path", "<profile>/data/opencode/auth.json"),
    ("Read", "file_path", "<profile>/data/opencode/opencode.db"),
    ("Read", "file_path", "<profile>/tmp/../data/opencode/opencode.db"),
    ("Grep", "path", "<profile>/data"),
    ("Glob", "path", "<profile>/data"),
    ("Glob", "pattern", "<profile>/data/**/*.db"),
    # A folder that holds the serve folder or the data folder is closed to the file tools.
    ("Grep", "path", "<profile>"),
    ("Grep", "path", "<profile>/state"),
    ("Grep", "path", "<home>"),
    ("Grep", "path", "/"),
    ("Glob", "path", "<profile>"),
    ("Read", "file_path", "<profile>"),
    ("Read", "file_path", "<home>"),
    ("Glob", "pattern", "<profile>/*"),
    ("Glob", "pattern", "<profile>/st*"),
    ("Glob", "pattern", "<home>/*"),
    # And to every shell program that may read what is under it.
    ("Bash", "command", "grep -r . <home>"),
    ("Bash", "command", "grep -r . <profile>/state"),
    ("Bash", "command", "grep -r . /"),
    ("Bash", "command", "grep -r x .."),
    ("Bash", "command", "cp -r <home> <project>/copy"),
    ("Bash", "command", "cp -r <root> <project>/copy"),
    ("Bash", "command", "rm -r <home>"),
    ("Bash", "command", "tar cf - -C <home> profile | tar xOf -"),
    ("Bash", "command", "rsync -a <home>/ <project>/copy/"),
    ("Bash", "command", "find <home> -type f -exec cat {} +"),
    ("Bash", "command", "cd <home> && grep -r . ."),
    ("Bash", "command", "cd <home> && cp -r . <project>/copy"),
    ("Bash", "command", "cat <home>/*/state/serve/password"),
    ("Bash", "command", "ls <home> | grep x"),
    ("Bash", "command", "rg foo <home>"),
    ("Bash", "command", "cd <home> && git status"),
    ("Bash", "command", "bash -c 'grep -r . <home>'"),
    ("Bash", "command", "grep -r . ~"),
]
DATA_AND_ANCESTORS_ALLOWED = [
    ("Read", "file_path", "<profile>/plugin/coven/index.ts"),
    ("Grep", "path", "<profile>/plugin"),
    ("Grep", "path", "<profile>/config"),
    ("Grep", "path", "<project>"),
    ("Glob", "pattern", "<project>/*.md"),
    ("Glob", "pattern", "<profile>/config/**/*.md"),
    ("Bash", "command", "ls <home>"),
    ("Bash", "command", "ls -la ~"),
    ("Bash", "command", "cd <home>"),
    ("Bash", "command", "cd .. && ls"),
    ("Bash", "command", "stat <home>"),
    ("Bash", "command", "test -d <home> && echo yes"),
    ("Bash", "command", "du -sh <root>"),
    ("Bash", "command", "mkdir -p <root>/out"),
    ("Bash", "command", "dirname <home>/profile.d"),
    ("Bash", "command", "echo <home>"),
    ("Bash", "command", "grep -r foo ."),
    ("Bash", "command", "grep -r foo <project>"),
    ("Bash", "command", "grep -rn x /etc/hostname"),
]


@pytest.mark.parametrize(("tool", "field", "value"), DATA_AND_ANCESTORS_REFUSED)
def test_the_data_folder_and_the_folders_above_the_serve_folder_are_refused(
    world: World, tool: str, field: str, value: str
) -> None:
    assert world.call(tool, field, value)


@pytest.mark.parametrize(("tool", "field", "value"), DATA_AND_ANCESTORS_ALLOWED)
def test_reads_that_cannot_reach_the_serve_or_data_folder_stay_allowed(
    world: World, tool: str, field: str, value: str
) -> None:
    assert world.call(tool, field, value) is None


COVEN_ANCESTOR_REFUSED = [
    "rm -r <projects>",
    "cp -r <projects> <project>/copy",
    "mv <projects> <project>/copy",
    "rsync -a <projects>/ <project>/copy/",
    "tar cf <project>/x.tar <projects>",
    "find <projects> -name x -exec sed -i s/a/b/ {} +",
    "cd <projects> && rm -r .",
    "bash -c 'rm -r <projects>'",
    "cat <coven>/.. > <project>/out",
    "cat x > <projects>/..",
]
COVEN_ANCESTOR_ALLOWED = [
    "cd <projects> && git status",
    "rg foo <projects>",
    "grep -r foo <projects>",
    "ls <projects>",
    "cat <coven>/../other.md",
    "find <project> -name x",
    "git -C <projects> status",
]


@pytest.mark.parametrize("command", COVEN_ANCESTOR_REFUSED)
def test_a_folder_above_the_coven_root_is_refused_on_a_line_that_writes(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", COVEN_ANCESTOR_ALLOWED)
def test_a_folder_above_the_coven_root_is_open_to_programs_that_only_read(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


def test_the_coven_and_profile_ancestors_follow_their_own_rules(world: World) -> None:
    assert world.call("Bash", "command", "rg foo <projects>") is None
    assert world.call("Bash", "command", "rg foo <home>")
    assert world.call("Bash", "command", "rg foo <root>")
    assert world.call("Bash", "command", "ls <home> <projects>") is None
    assert world.call("Grep", "path", "<projects>") is None
    assert world.call("Read", "file_path", "<projects>") is None
    assert world.call("Write", "file_path", "<projects>/new.md") is None


def test_a_folder_that_is_an_option_value_is_a_path_not_a_program(world: World) -> None:
    refused = ["npm --prefix opencode test", "tsc -p opencode", "xargs opencode"]
    for command in refused:
        assert world.call("Bash", "command", command)  # no such folder here
    touch(world.project / "opencode" / "package.json")
    assert world.call("Bash", "command", "npm --prefix opencode test") is None
    assert world.call("Bash", "command", "tsc -p opencode") is None
    assert world.call("Bash", "command", "npm --prefix ./opencode/ run build") is None
    assert world.call("Bash", "command", "npm --prefix opencode exec opencode db")
    assert world.call("Bash", "command", "xargs opencode")
    assert world.call("Bash", "command", "npm --prefix opencode exec -- opencode db")
    assert world.call("Bash", "command", "tsc -p opencode-ai") is not None


def test_a_grep_or_glob_with_no_path_reads_the_cwd(world: World) -> None:
    assert world.call("Grep", "pattern", "password", cwd=world.profile.parent)
    assert world.call("Grep", "pattern", "password", cwd=world.profile)
    assert world.call("Glob", "pattern", "*.md", cwd=world.profile.parent)
    assert world.call("Grep", "pattern", "password") is None
    assert world.call("Glob", "pattern", "*.md") is None


def test_the_coven_worktrees_folder_is_open_to_the_shell_and_the_file_tools(world: World) -> None:
    worktree = world.coven / ".claude" / "worktrees" / "x"
    assert world.call("Bash", "command", "cat hooks/deny_secrets.py", cwd=worktree) is None
    assert world.call("Bash", "command", "git status", cwd=worktree) is None
    assert world.call("Write", "file_path", "hooks/new.py", cwd=worktree) is None
    assert world.call("Bash", "command", "cat ../../../pyproject.toml", cwd=worktree)
    assert world.call("Write", "file_path", "to-src/coven/cli.py", cwd=worktree)


SUBSTITUTION_REFUSED = [
    "$(echo opencode) db",
    "`echo opencode` db",
    "$(printf opencode) api session.list",
    "cat $(echo <home>)/profile/state/serve/password",
    "d=$(echo <home>); cat $d/profile/state/serve/password",
    "x=`echo <home>`; cat $x/profile/state/serve/password",
    'cd "$(printf %s <profile>/state)" && cat serve/password',
    "cd $(echo <profile>/state) && cat serve/password",
    "d=$(echo <profile>/state); cd $d && cat serve/password",
    'sqlite3 "$(printenv XDG_DATA_HOME)"/opencode/opencode.db',
    "echo x > `echo <home>`/profile/config/opencode/opencode.jsonc",
    "d=$(echo <profile>/tmp/body.md); echo x > $d",
    "cat /opt/$(echo x)",
    "env $(echo opencode) db",
    "sudo -u x $(echo opencode) db",
    "FOO=1 `echo opencode` db",
    "bash -c '$(echo opencode) db'",
    "ls && $(echo opencode) db",
    "(`echo opencode` db)",
    "echo ok; $(echo opencode) db",
]
SUBSTITUTION_ALLOWED = [
    "echo $(date)",
    "echo `date`",
    "echo $(date) > out.txt",
    'echo "today is $(date +%F)"',
    "x=$(date); echo $x",
    "git commit -m \"$(cat <<'EOF'\nmessage\nEOF\n)\"",
    "echo $((1 + 2))",
]


@pytest.mark.parametrize("command", SUBSTITUTION_REFUSED)
def test_a_substitution_that_builds_a_program_or_a_path_is_refused(
    world: World, command: str
) -> None:
    text = world.call("Bash", "command", command)
    assert text
    assert "inline the substitution or write the path literally" in text


@pytest.mark.parametrize("command", SUBSTITUTION_ALLOWED)
def test_a_substitution_in_an_argument_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


@pytest.mark.parametrize("name", sorted(wrapper_commands.WRAPPERS | wrapper_commands.LAUNCHERS))
def test_every_command_the_shared_table_names_is_followed_to_opencode(
    world: World, name: str
) -> None:
    assert world.call("Bash", "command", f"{name} opencode db")


@pytest.mark.parametrize("name", sorted(wrapper_commands.SHELLS))
def test_every_shell_of_the_shared_table_runs_command_strings_and_stdin(
    world: World, name: str
) -> None:
    assert world.call("Bash", "command", f"{name} -c 'opencode db'")
    assert world.call("Bash", "command", f"{name} -c 'cat <serve>/password'")
    assert world.call("Bash", "command", f"cat script | {name}")
    assert world.call("Bash", "command", f"{name} -c 'npm test'") is None
    assert world.call("Bash", "command", f"{name} -c 'opencode --version'") is None


def test_a_glob_that_reaches_the_match_cap_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    for index in range(5):
        touch(world.project / "many" / f"f{index}.txt")
    touch(world.project / "few" / "a.txt")
    touch(world.project / "few" / "b.txt")
    monkeypatch.setattr(guard, "MAX_GLOB_MATCHES", 3)
    for tool, field, value in (
        ("Bash", "command", "cat <project>/many/*.txt"),
        ("Glob", "pattern", "<project>/many/*.txt"),
    ):
        text = world.call(tool, field, value)
        assert text
        assert "too many matches; narrow the glob" in text
    assert world.call("Bash", "command", "cat <project>/few/*.txt") is None
    assert world.call("Glob", "pattern", "<project>/few/*.txt") is None


def call_in(world: World, command: str, workdir: Path) -> str | None:
    """A shell call whose working folder is `workdir`."""
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command, "workdir": str(workdir)},
        "cwd": str(world.project),
    }
    return guard.refusal(payload, world.profile, world.serve, world.coven, world.port)


# Round 3, A: a program run in a folder that holds a closed place reads it without naming a path.
READS_IN_THE_WORKING_FOLDER = [
    "rg password",
    "grep -r password",
    "grep -R password",
    "git grep --no-index password",
    "ag password",
    "find -type f -name password",
]
BARE_CD_REFUSED = [
    "cd && grep -r --include=password ''",
    "cd -P && grep -rh --include=password ''",
    "cd -L && grep -r x .",
    "cd -- && grep -r x .",
    "cd && rg --hidden -g password ''",
    "cd ; git grep --no-index password",
    "cd ~ && rg password",
    "cd $HOME && rg password",
]
BARE_CD_ALLOWED = ["cd && ls", "cd -P && pwd", "cd .. && ls", "cd && ls -la", "cd -- && stat ."]


@pytest.mark.parametrize("command", READS_IN_THE_WORKING_FOLDER)
def test_a_program_that_reads_the_working_folder_is_refused_above_the_profile(
    world: World, command: str
) -> None:
    assert call_in(world, command, world.profile.parent)
    assert call_in(world, command, world.root)
    assert call_in(world, command, world.project) is None


def test_a_listing_in_a_folder_above_the_profile_is_allowed(world: World) -> None:
    assert call_in(world, "ls", world.profile.parent) is None
    assert call_in(world, "pwd", world.root) is None
    assert call_in(world, "cd .. && ls", world.profile.parent) is None


@pytest.mark.parametrize("command", BARE_CD_REFUSED)
def test_a_cd_to_a_folder_above_the_profile_then_a_reading_program_is_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", BARE_CD_ALLOWED)
def test_a_cd_then_a_program_that_only_lists_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# Round 3, B: a variable set from a command substitution has no value the guard knows.
UNKNOWN_VARIABLE_REFUSED = [
    "x=$(echo opencode); $x db",
    "x=`echo opencode`; $x db",
    "X=$(echo b3BlbmNvZGUgZGI= | base64 -d); eval $X",
    'X=$(echo b3BlbmNvZGUgZGI= | base64 -d); bash -c "$X"',
    "X=$(echo b3BlbmNvZGUgZGI= | base64 -d); $X",
    "d=$(echo <serve>/passwor)d; cat $d",
    "export X=$(date); sh -c $X",
    # Ruling 20: after eval, -c, source or `.`, next to a `/`, or as a cd target.
    "X=$(date); source $X",
    "X=$(date); . $X",
    'X=$(date); sh -c "$X"',
    'X=$(date); eval "$X"',
    "d=$(date); cat $d/password",
    "d=$(date); cat ${d}/password",
    "d=$(date); cd $d && ls",
]
UNKNOWN_VARIABLE_ALLOWED = [
    "d=$(date); echo $d",
    'd=$(date); echo "$d"',
    "d=$(date); printf %s $d",
    "x=1; cat README.md",
    "d=$(date)",
    # Ruling 20: a plain argument of any program.
    "sha=$(git rev-parse HEAD); git log $sha",
    "pid=$(cat p.pid); kill $pid",
    "branch=$(git branch --show-current); git push origin $branch",
    "d=$(date); cat $d",
    'd=$(date); cat "$d"',
    "d=$(date); cat ${d}",
    "d=$(date); cp $d <project>/copy",
]


@pytest.mark.parametrize("command", UNKNOWN_VARIABLE_REFUSED)
def test_a_variable_set_from_a_substitution_is_refused_where_it_runs_or_builds_a_path(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", UNKNOWN_VARIABLE_ALLOWED)
def test_a_variable_set_from_a_substitution_may_be_a_plain_argument(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


# Round 3, C: a folder named opencode is a path only where a program is known to take one.
OPENCODE_FOLDER_REFUSED = [
    "uv run -q opencode db",
    "uv run --no-project opencode db",
    "uvx -q opencode db",
    "pipx run --no-cache opencode db",
    "pdm run -v opencode db",
    "conda run --no-capture-output opencode db",
    "valgrind -q opencode db",
    "firejail --quiet opencode db",
    "prlimit --nofile=1024 opencode db",
    "gdb --args opencode db",
    "ssh-agent -s opencode db",
    "dbus-run-session --config-file=x opencode db",
    "npm --prefix opencode exec opencode db",
    "npm --prefix opencode exec -- opencode db",
    "env npm --prefix opencode test",
    "tsc -x opencode",
    "npm -x opencode test",
]
OPENCODE_FOLDER_ALLOWED = [
    "npm --prefix opencode test",
    "tsc -p opencode",
    "tsc --project opencode",
    "pnpm -C opencode test",
    "yarn --dir opencode test",
    "npm --prefix ./opencode run build",
    "npm --prefix opencode/ run build",
    "git -C opencode status",
]


@pytest.mark.parametrize("command", OPENCODE_FOLDER_REFUSED)
def test_a_folder_named_opencode_is_not_a_path_after_a_launcher(world: World, command: str) -> None:
    touch(world.project / "opencode" / "package.json")
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", OPENCODE_FOLDER_ALLOWED)
def test_a_folder_named_opencode_is_a_path_for_a_program_that_takes_one(
    world: World, command: str
) -> None:
    touch(world.project / "opencode" / "package.json")
    assert world.call("Bash", "command", command) is None


# Round 3, D: options and variables that make git, man and rg run a command.
RUNS_A_COMMAND_REFUSED = [
    "git bisect run opencode db",
    "git bisect run sh -c 'echo x'",
    "git -c alias.x='!opencode db' x",
    "git -c core.pager='opencode db' log",
    "git -c core.sshCommand=x fetch",
    "git -ccore.pager=x log",
    "git -C . -c core.pager=x log",
    "git rebase --exec 'opencode db' HEAD~1",
    "git rebase -x 'opencode db' HEAD~1",
    "git submodule foreach 'opencode db'",
    "git difftool -y -x 'opencode db'",
    "git difftool --extcmd=x",
    "GIT_PAGER='opencode db' git log",
    "GIT_SSH_COMMAND=x git fetch",
    "export GIT_EXTERNAL_DIFF=x",
    "man -P 'opencode db' ls",
    "man --pager=x ls",
    "PAGER='opencode db' man ls",
    "MANPAGER=x man ls",
    "rg --pre opencode x",
    "rg --pre-glob '*.x' y",
    "env git -c core.pager=x log",
    # Round 4, M1: a short-flag bundle that holds the option.
    "git rebase -qx 'opencode db' HEAD~1",
    "git difftool -yx 'opencode db'",
    "man -aP 'opencode db' ls",
    # Round 4, M7: an assignment before the program, under env, or exported.
    "env GIT_PAGER=x git log",
    "sudo GIT_PAGER=x git log",
    "export PAGER=x; man ls",
    "EDITOR=x git commit",
    "bash -c 'GIT_PAGER=x git log'",
]
RUNS_A_COMMAND_ALLOWED = [
    "git commit -m 'fix opencode db'",
    "git log --oneline",
    "git bisect start",
    "git rebase -i HEAD~2",
    "git submodule status",
    "git difftool HEAD~1",
    "git -C . status",
    "man ls",
    "rg foo",
    "git commit -m 'set PAGER later'",
    # Round 4, M1: the same bundles without the option.
    "git rebase -qi HEAD~2",
    "git difftool -y HEAD~1",
    "man -a ls",
    # Round 4, M7: the names as text, not as an assignment.
    "git commit -m 'docs: set PAGER=less in the guide'",
    "echo GIT_DIR=x",
    "grep -rn GIT_PAGER= .",
]


@pytest.mark.parametrize("command", RUNS_A_COMMAND_REFUSED)
def test_an_option_or_variable_that_makes_a_program_run_a_command_is_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", RUNS_A_COMMAND_ALLOWED)
def test_the_same_programs_without_such_an_option_are_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# Round 3, E: a folder that holds the coven root is closed unless every program only reads.
COVEN_ANCESTOR_WRITERS_REFUSED = [
    "zip -rm <project>/z.zip <projects>",
    "gio trash <projects>",
    "7z a -sdel <project>/z.7z <projects>",
    "chgrp -R x <projects>",
    "setfacl -R -m u:x:rwx <projects>",
    "git -C <projects> clean -fdx",
    "find <projects> -delete",
    "find <projects> -rm",
    "find <projects> -name x -fprint <project>/out",
    "git -C <projects> branch -D x",
    "echo x <projects>",
]
COVEN_ANCESTOR_READERS_ALLOWED = [
    "cd <projects> && git status",
    "rg foo <projects>",
    "git -C <projects> status",
    "find <projects> -name x",
    "git -C <projects> branch",
    "git -C <projects> branch --list",
    "git -C <projects> log --oneline",
    "tree <projects>",
    "ag foo <projects>",
]


@pytest.mark.parametrize("command", COVEN_ANCESTOR_WRITERS_REFUSED)
def test_a_folder_above_the_coven_root_is_refused_to_a_program_that_is_not_read_only(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", COVEN_ANCESTOR_READERS_ALLOWED)
def test_a_folder_above_the_coven_root_is_open_to_the_read_only_allowlist(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


def test_every_list_of_finds_acting_words_knows_the_same_words() -> None:
    """The words by which `find` deletes, writes or runs something: an action that one list knows is
    known to all three, one of which matches by prefix. FIND_ACTIONS of this guard and of
    pm_permissions are no such lists: they hold only the actions that are followed by a command."""
    prod_guard = load_module(HOOKS / "prod_guard.py", "coven_prod_guard_lists")
    prefixes = prod_guard.FIND_ACTION_PREFIXES
    words = {*prefixes, *prod_guard.FIND_ACTIONS, *guard.FIND_WRITING_ACTIONS}
    unknown = {
        "prod_guard.FIND_ACTION_PREFIXES": {w for w in words if not w.startswith(prefixes)},
        "prod_guard.FIND_ACTIONS": words - prod_guard.FIND_ACTIONS,
        "opencode_server_guard.FIND_WRITING_ACTIONS": words - guard.FIND_WRITING_ACTIONS,
    }
    assert unknown == dict.fromkeys(unknown, set())


def test_a_working_folder_above_the_coven_root_follows_the_same_rule(world: World) -> None:
    projects = world.coven.parent
    assert call_in(world, "find -delete", projects)
    assert call_in(world, "find -name pyproject.toml -delete", projects)
    assert call_in(world, "find . -exec rm {} +", projects)
    assert call_in(world, "git commit -am x", projects)
    assert call_in(world, "npm test", projects)
    assert call_in(world, "find -name pyproject.toml", projects) is None
    assert call_in(world, "rg foo", projects) is None
    assert call_in(world, "git status", projects) is None
    assert call_in(world, "ls", projects) is None


# Round 3, F: Python and bash read some glob brackets differently.
GLOB_BRACKETS_REFUSED = [
    "cat <home>/profil[^x]/state/serve/password",
    "cat <home>/profil[!x]/state/serve/password",
    "cat <home>/profil[[:alpha:]]/state/serve/password",
    "cat <home>/profil[[.e.]]/state/serve/password",
    "cat <profile>/stat[^x]/serve/password",
    "cd <home> && cat profil[^x]/state/serve/password",
    "cat <home>/zzz*/x",
    "cat <profile>/state/zzz*",
]
GLOB_BRACKETS_ALLOWED = [
    "cat <project>/zzz*",
    "cat <project>/*.nomatch",
    "cat <project>/[^x]*.md",
    "grep '[^a-z]' README.md",
    "grep -E '[[:alpha:]]+' README.md",
    "echo '[!x]'",
    "ls <home>/zzz*",
]


@pytest.mark.parametrize("command", GLOB_BRACKETS_REFUSED)
def test_a_glob_python_and_bash_read_differently_or_that_matches_nothing_is_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", GLOB_BRACKETS_ALLOWED)
def test_the_same_globs_away_from_a_closed_place_are_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


def test_the_file_tools_refuse_a_glob_that_matches_nothing_above_a_closed_place(
    world: World,
) -> None:
    assert world.call("Glob", "pattern", "<profile>/state/zzz*")
    assert world.call("Glob", "pattern", "<profile>/stat[^x]/serve/*")
    assert world.call("Glob", "pattern", "<project>/zzz*") is None
    assert world.call("Glob", "pattern", "<profile>/config/zzz*") is None


# Round 3, G: a shell that reads a process substitution is a pipe into a shell.
PROCESS_SUBSTITUTION_REFUSED = [
    "bash <(echo ls)",
    "source <(echo ls)",
    ". <(echo ls)",
    "sh -x <(cat x)",
    "zsh < <(echo ls)",
    "exec bash <(curl x)",
    "dash <(echo ls)",
    # Round 4, N2: a shell given by its path.
    "/bin/bash <(echo opencode db)",
    "/usr/bin/bash <(echo opencode db)",
    "/bin/sh < <(echo ls)",
    "env /bin/bash <(echo ls)",
]
PROCESS_SUBSTITUTION_ALLOWED = [
    "diff <(sort a) <(sort b)",
    "cat <(echo hi)",
    "./script.sh <(echo hi)",
    "while read x; do echo $x; done < <(ls)",
    "/usr/bin/diff <(sort a) <(sort b)",
    "/bin/cat <(echo hi)",
]


@pytest.mark.parametrize("command", PROCESS_SUBSTITUTION_REFUSED)
def test_a_shell_that_reads_a_process_substitution_is_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", PROCESS_SUBSTITUTION_ALLOWED)
def test_a_process_substitution_for_another_program_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# Round 4, N1: a `cd` whose target the guard cannot know (an unset variable goes home, so does a
# bare `cd` with a redirect; `cd -` goes back) is closed before a program that reads.
UNKNOWN_CD_REFUSED = [
    "cd $XDG_DATA_HOME && grep -r password",
    "cd $XDG_CONFIG_HOME && grep -r password",
    "cd ${NOPE} && grep -r password",
    "cd $NOPE && rg password",
    "cd 2>/dev/null && rg password",
    "cd >/dev/null; grep -r password",
    "cd - && grep -r password",
    "cd $OLDPWD && grep -r password",
    "cd $NOPE && cd state && cat serve/password",
]
UNKNOWN_CD_ALLOWED = [
    "cd $NOPE && ls",
    "cd - && pwd",
    "cd 2>/dev/null && ls",
    "cd <project> 2>/dev/null && rg password",
    "cd <project> >/dev/null && grep -r password",
]
UNSET_IN_THE_HOOK = ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "NOPE", "OLDPWD")


@pytest.mark.parametrize("command", UNKNOWN_CD_REFUSED)
def test_a_cd_to_a_folder_the_guard_cannot_know_is_refused_before_a_reading_program(
    world: World, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in UNSET_IN_THE_HOOK:
        monkeypatch.delenv(name, raising=False)
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", UNKNOWN_CD_ALLOWED)
def test_a_cd_the_guard_cannot_know_then_a_listing_is_allowed(
    world: World, command: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in UNSET_IN_THE_HOOK:
        monkeypatch.delenv(name, raising=False)
    assert world.call("Bash", "command", command) is None


def test_an_unknown_cd_target_is_refused_where_home_does_not_hold_the_profile(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NOPE", raising=False)
    monkeypatch.setenv("HOME", str(world.project))
    assert world.call("Bash", "command", "cd $NOPE && grep -r password")
    assert world.call("Bash", "command", "cd - && rg password")
    assert world.call("Bash", "command", "cd $NOPE && ls") is None


# Round 4, N3: `source` and `.` read a pipe, a heredoc or a here-string as a shell does.
SOURCE_STDIN_REFUSED = [
    "echo 'opencode db' | source /dev/stdin",
    "echo 'opencode db' | . /dev/stdin",
    "source /dev/stdin <<< 'opencode db'",
    ". /dev/stdin <<< 'opencode db'",
    "source /dev/stdin <<<'opencode db'",
    "echo ls | source /dev/stdin",
    "source /dev/stdin <<EOF\nopencode db\nEOF",
]
SOURCE_STDIN_ALLOWED = [
    "source scripts/setup.sh",
    ". scripts/setup.sh",
    "source /dev/stdin <<< 'echo hi'",
    "cat <<< 'opencode db'",
    "echo ls | cat",
]


@pytest.mark.parametrize("command", SOURCE_STDIN_REFUSED)
def test_source_reading_a_pipe_or_a_here_string_is_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", SOURCE_STDIN_ALLOWED)
def test_source_of_a_file_or_a_harmless_string_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# PR A fix wave, 1: a quoted heredoc body is literal text, not a command substitution.
HEREDOC_REFUSED = [
    "cat <<EOF\n$(echo opencode) db\nEOF",
    "gh pr create --title t --body-file - <<EOF\n`echo opencode` db\nEOF",
    "bash <<'EOF'\nopencode db\nEOF",
    "sh <<'EOF'\n`echo opencode` db\nEOF",
]
HEREDOC_ALLOWED = [
    "gh pr create --title t --body-file - <<'EOF'\n## Summary\n\n`a` b\n\n```bash\nnpm test\n```\nEOF",
    "gh pr create --title t --body \"$(cat <<'EOF'\n## Summary\n`a` b\n```\nx\n```\nEOF\n)\"",
    "git commit -F - <<'EOF'\nfix: x\n\n`a` b\nEOF",
    'git commit -F - <<"EOF"\n`a` b\n$(c) d\nEOF',
    "git commit -F - <<\\EOF\n`a` b\nEOF",
    "git commit -F - <<-'EOF'\n\t`a` b\n\tEOF",
]


@pytest.mark.parametrize("command", HEREDOC_REFUSED)
def test_an_unquoted_heredoc_or_one_into_a_shell_is_still_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", HEREDOC_ALLOWED)
def test_a_quoted_heredoc_body_with_backticks_is_literal_text(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# PR A fix wave, 2: a working folder in the coven checkout runs the read-only allowlist and adds
# worktrees under .claude/worktrees/.
IN_COVEN_ALLOWED = [
    "git status",
    "git log --oneline",
    "git diff HEAD~1",
    "git worktree list",
    "git worktree add .claude/worktrees/t1 -b t1",
    "git worktree add -b t1 .claude/worktrees/t1",
    "git worktree add <coven>/.claude/worktrees/t2 main",
    "rg foo",
    "cat pyproject.toml",
    "ls hooks",
    "git status 2>/dev/null",
]
IN_COVEN_REFUSED = [
    "touch x",
    "git commit -am x",
    "rm pyproject.toml",
    "git worktree add /tmp/x",
    "git worktree add ../x",
    "git worktree remove .claude/worktrees/x",
    "npm test",
    "echo x > notes.md",
    "cat <profile>/profile.json",
]


@pytest.mark.parametrize("command", IN_COVEN_ALLOWED)
def test_a_working_folder_in_the_coven_checkout_runs_reading_programs(
    world: World, command: str
) -> None:
    assert call_in(world, world.fill(command), world.coven) is None


@pytest.mark.parametrize("command", IN_COVEN_REFUSED)
def test_a_working_folder_in_the_coven_checkout_refuses_writes(world: World, command: str) -> None:
    text = call_in(world, world.fill(command), world.coven)
    assert text


def test_the_coven_checkout_refusal_names_the_worktrees_folder(world: World) -> None:
    text = call_in(world, "touch x", world.coven)
    assert text
    assert ".claude/worktrees/" in text


# PR A fix wave, 3: from a working folder that holds the profile, a line that first moves to a
# literal folder holding no closed place is judged from there.
FROM_HOME_ALLOWED = [
    "cd proj && git log",
    "git -C proj status",
    "cd proj && grep -r x .",
    "pushd proj && rg x",
    "env -C proj grep -r x .",
    "cd proj && npm test",
]
FROM_HOME_REFUSED = [
    "grep -r password",
    "cat notes.md",
    "cd proj && cd .. && grep -r password",
    "cd . && grep -r password",
    "cd ~ && grep -r password",
    "git -C . grep password",
    "git -C proj status; grep -r password",
    "git -C proj status && grep -r password",
    "(cd proj && ls); grep -r password",
    "pushd proj && popd && grep -r password",
    "cd missing; grep -r password",
    "cd proj && cat ../profile/state/serve/password",
    "cd profile && ls -R",
]


@pytest.fixture
def home_with_a_project(world: World) -> Path:
    home = world.profile.parent
    touch(home / "proj" / "README.md")
    touch(home / "notes.md")
    return home


@pytest.mark.parametrize("command", FROM_HOME_ALLOWED)
def test_a_line_that_first_moves_into_a_project_is_judged_from_there(
    world: World, home_with_a_project: Path, command: str
) -> None:
    assert call_in(world, command, home_with_a_project) is None


@pytest.mark.parametrize("command", FROM_HOME_REFUSED)
def test_a_reading_program_run_from_a_folder_that_holds_the_profile_is_refused(
    world: World, home_with_a_project: Path, command: str
) -> None:
    assert call_in(world, command, home_with_a_project)


def test_the_working_folder_refusal_says_to_cd_into_a_project(
    world: World, home_with_a_project: Path
) -> None:
    text = call_in(world, "grep -r password", home_with_a_project)
    assert text
    assert "the working folder holds coven's profile; cd into a project folder first" in text
    assert "`cd <dir> && ...`" in text
    assert "a `;` or a new line does not count" in text


def test_the_checkout_refusal_says_how_to_enter_a_worktree(world: World) -> None:
    text = call_in(world, "touch x", world.coven)
    assert text
    assert "`cd .claude/worktrees/<name> && ...`" in text
    assert "a `;` or a new line does not count" in text


# PR A fix wave, 5: `opencode.exe` and `opencode serve` as one word name opencode.
OPENCODE_WORD_REFUSED = [
    "pkill -f 'opencode serve'",
    "pkill -f opencode.exe",
    "killall opencode.exe",
    "opencode.exe db",
]
OPENCODE_WORD_ALLOWED = ["pkill -f vite", "killall node", "grep 'opencode serve' notes.md"]


@pytest.mark.parametrize("command", OPENCODE_WORD_REFUSED)
def test_a_word_that_names_opencode_with_a_suffix_is_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", OPENCODE_WORD_ALLOWED)
def test_other_process_names_are_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# PR A fix wave, 7: WebFetch to the server's port.
def test_web_fetch_to_the_server_port_is_refused(world: World) -> None:
    for url in (f"http://127.0.0.1:{PORT}/session", f"http://localhost:{PORT}/api"):
        assert world.call("WebFetch", "url", url)
    assert world.call("WebFetch", "url", "https://example.com/") is None


# PR A fix wave, 10 (Task 4 minors).
NULL_REDIRECTS_ALLOWED = [
    "ls <projects> 2>/dev/null",
    "ls <projects> >/dev/null",
    "ls <projects> &>/dev/null",
    "ls <projects> 2>&1",
    "rg foo <projects> 2>/dev/null | head",
]
WAVE_MINORS_REFUSED = [
    "ls <projects> > x",
    "ls <projects> 2>x",
    "x=$(echo opencode); uv run $x db",
    "x=$(echo opencode); uvx $x db",
    "x=$(echo opencode); pipx run $x db",
    "x=$(echo opencode); pdm run $x db",
    "x=$(echo opencode); poetry run $x db",
    "cd ~- && grep -r password",
    "cd ~-/ && grep -r password",
    "pushd ~- && grep -r password",
    "cd ~1 && grep -r password",
    "cd ~+1 && grep -r password",
    "cd ~-1 && grep -r password",
    "GIT_PAGER+=x git log",
    "git rebase --ex 'opencode db' HEAD~1",
    "git rebase --exe='opencode db' HEAD~1",
    "git difftool --ext 'opencode db'",
    "git difftool --ex='opencode db'",
    "man --pag 'opencode db' ls",
    "man --page='opencode db' ls",
    "GIT_PAGER=more git log",
    "GIT_PAGER=$X git log",
    "PAGER='cat x' man ls",
    "GIT_EDITOR=cat git commit",
]
WAVE_MINORS_ALLOWED = [
    *NULL_REDIRECTS_ALLOWED,
    "x=$(date); uv run pytest -k $x",
    "cd ~+ && grep -r x",
    "cd ~- && ls",
    "git rebase --edit-todo",
    "git rebase --empty=drop HEAD~1",
    "git difftool --dir-diff HEAD~1",
    "man --prompt=x ls",
    "GIT_PAGER=cat git log",
    "GIT_PAGER=less git log",
    "GIT_PAGER= git log",
    "GIT_PAGER='' git log",
    "PAGER=cat man ls",
]


@pytest.mark.parametrize("command", WAVE_MINORS_REFUSED)
def test_the_task_4_minors_of_the_fix_wave_are_refused(world: World, command: str) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", WAVE_MINORS_ALLOWED)
def test_their_near_allows_stay_open(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


def test_the_unknown_cd_refusal_says_to_write_the_folder_literally(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NOPE", raising=False)
    text = world.call("Bash", "command", "cd $NOPE && grep -r password")
    assert text
    assert "write the folder literally" in text


# Task 7b, 1: from coven's checkout, a line that first moves into a worktree under
# .claude/worktrees/ is judged from that worktree.
INTO_A_WORKTREE_ALLOWED = [
    "cd .claude/worktrees/t1 && git commit -am x",
    "cd .claude/worktrees/t1 && git add -A && git commit -am x",
    "cd .claude/worktrees/t1 && uv run pytest",
    "git -C .claude/worktrees/t1 status",
    "git -C .claude/worktrees/t1 commit -am x",
    "cd <coven>/.claude/worktrees/t1 && touch x",
    "pushd .claude/worktrees/t1 && npm test",
    "cd .claude/worktrees/t1 2>/dev/null && touch x",
    "cd .claude/worktrees/t1 && echo x > notes.md",
    "cd .claude/worktrees/t1 && printf x > notes.md",
    "cd .claude/worktrees/t1 && mkdir x",
    "cd .claude/worktrees/t1 && echo ~-",
]
INTO_A_WORKTREE_REFUSED = [
    "cd .claude/worktrees/t1\ngit commit -am x",
    "cd .claude/worktrees/t1 && :; git commit -am x",
    "cd .claude/worktrees/t1/../.. && touch x",
    "cd .claude/worktrees && rm -rf ../..",
    "touch x",
    "cd .claude/worktrees/t1 && cd ../.. && git commit -am x",
    "cd .claude/worktrees/t1 && touch ../../../pyproject.toml",
    "cd .claude/worktrees/t1 > pyproject.toml && ls",
    "cd .claude/worktrees/t1 | git commit -am x",
    "cd .claude/worktrees/t1 || git commit -am x",
    "cd .claude/worktrees/t1 & git commit -am x",
    "cd .claude/worktrees/t1 && cat <profile>/profile.json",
    "git -C .claude/worktrees/t1 status; touch x",
    "cd .claude/worktrees/missing && touch x",
    "cd .claude/worktrees/t1 && cd - && touch x",
    "cd .claude/worktrees/t1 && cd <coven> && touch x",
    "pushd .claude/worktrees/t1 && popd && touch x",
    "cd .claude/worktrees/t1 && touch $OLDPWD/x",
    # Fix round 1, I1: a word-less redirection before the move writes from the working folder.
    "> hooks/deny_secrets.py; cd .claude/worktrees/t1 && ls",
    # Fix round 1, I2: the shell's remembered folders and a `cd -` lead back to the checkout.
    "cd .claude/worktrees/t1 && echo x > ~-/pyproject.toml",
    "cd .claude/worktrees/t1 && mkdir ~-/x",
    "pushd .claude/worktrees/t1 && printf x > ~1/hooks/deny_secrets.py",
    "cd .claude/worktrees/t1 && echo x > ~+1/pyproject.toml",
    "cd .claude/worktrees/t1 && echo x > ~-1/pyproject.toml",
    "cd .claude/worktrees/t1 && cd - && echo x > pyproject.toml",
    "cd .claude/worktrees/t1 && cd - && printf x > pyproject.toml",
    "cd .claude/worktrees/t1 && cd - && mkdir x",
]


@pytest.fixture
def worktree_t1(world: World) -> Path:
    worktree = world.coven / ".claude" / "worktrees" / "t1"
    touch(worktree / "README.md")
    return worktree


@pytest.mark.parametrize("command", INTO_A_WORKTREE_ALLOWED)
def test_a_line_that_first_moves_into_a_worktree_is_judged_from_there(
    world: World, worktree_t1: Path, command: str
) -> None:
    assert call_in(world, world.fill(command), world.coven) is None


@pytest.mark.parametrize("command", INTO_A_WORKTREE_REFUSED)
def test_a_line_that_does_not_stay_in_a_worktree_follows_the_checkout_rule(
    world: World, worktree_t1: Path, command: str
) -> None:
    assert call_in(world, world.fill(command), world.coven)


# Task 7b, 2-4: the first move counts only when every later command is joined to it by `&&` (a
# pipe inside the `&&` list is fine); a `;` or a new line runs on when the `cd` fails at run
# time, in the working folder. It also writes no file; `pushd +N`/`-N` and `$OLDPWD`, `~-`,
# `~N` as words are folders the guard cannot know.
FIRST_MOVE_ALLOWED = [
    "cd proj && grep -r x .",
    "cd proj && grep -r x . && git log",
    "cd proj && grep -r x . | head",
    "cd proj &&\ngrep -r x .",
    "cd proj 2>/dev/null && grep -r x .",
    "pushd proj && pushd +1 && ls",
    "cd proj && echo $OLDPWD",
    "cd proj && echo ~-",
    "cd proj && ls ~- ~1",
]
FIRST_MOVE_REFUSED = [
    "cd proj\ngrep -r x .",
    "cd proj && :; grep -r x .",
    "cd proj && :\ngrep -r x .",
    "cd proj && grep -r x .; git log",
    "cd proj && git log || grep -r x .",
    "cd proj && ls & grep -r x .",
    "cd proj; grep -r x .",
    "cd proj; git log",
    "pushd proj; grep -r x .",
    "cd proj | grep -r password",
    "cd proj & grep -r password",
    "cd proj || grep -r password",
    "cd proj > profile/x && grep -r x .",
    "> profile/profile.json; cd proj && ls",
    "> profile/profile.json; cd proj && grep -r x .",
    "pushd proj && pushd +1 && grep -r password",
    "pushd proj && pushd -0 && grep -r password",
    "cd proj && cd -1 && grep -r password",
    "cd proj && grep -r password $OLDPWD",
    'cd proj && grep -r password "$OLDPWD"',
    "cd proj && grep -r password ${OLDPWD}",
    "cd proj && grep -r password ~-",
    "cd proj && grep -r password ~-/profile",
    "cd proj && grep -r password ~+1",
    "cd proj && grep -r password ~-1",
    "cd proj && grep -r password ~1",
]


@pytest.mark.parametrize("command", FIRST_MOVE_ALLOWED)
def test_a_first_move_followed_by_and_or_a_separator_is_judged_from_its_folder(
    world: World, home_with_a_project: Path, command: str
) -> None:
    assert call_in(world, command, home_with_a_project) is None


@pytest.mark.parametrize("command", FIRST_MOVE_REFUSED)
def test_a_first_move_that_may_not_hold_or_a_folder_not_known_is_refused(
    world: World, home_with_a_project: Path, command: str
) -> None:
    assert call_in(world, command, home_with_a_project)


REMEMBERED_FOLDERS = ["$OLDPWD", '"$OLDPWD"', "${OLDPWD}", "~-", "~1", "~+1", "~-1"]


@pytest.mark.parametrize("spelling", REMEMBERED_FOLDERS)
def test_a_previous_folder_word_is_refused_from_a_project_too(world: World, spelling: str) -> None:
    # From a project no first move is needed, so the refusal can only be the remembered-folder rule.
    text = world.call("Bash", "command", f"grep -r password {spelling}")
    assert text
    assert "a folder the shell remembers" in text
    assert world.call("Bash", "command", f"echo {spelling}") is None


def test_a_line_the_guard_cannot_read_from_home_says_so(
    world: World, home_with_a_project: Path
) -> None:
    text = call_in(world, 'cd proj && grep -r "${PATTERN}" .', home_with_a_project)
    assert text
    assert "could not read this line" in text
    assert "`${...}`" in text
    assert call_in(world, 'cd proj && grep -r "$PATTERN" .', home_with_a_project) is None


# Task 7b, 5: a launcher's program may stand after an option's value.
LAUNCHED_VARIABLE_REFUSED = [
    "x=$(echo opencode); uv run --with foo $x db",
    "x=$(echo opencode); uv run -p 3.12 $x db",
    "x=$(echo opencode); uvx --from foo $x db",
    "x=$(echo opencode); uv --directory foo run $x db",
    "x=$(echo opencode); poetry run -q $x db",
    "x=$(echo opencode); uv run --frozen --with foo $x db",
    "x=$(echo opencode); uv run -q $x db",
    "x=$(echo opencode); conda run -n env $x db",
]
LAUNCHED_VARIABLE_ALLOWED = [
    "sha=$(git rev-parse HEAD); uv run pytest -k $sha",
    "sha=$(git rev-parse HEAD); uv run -q pytest -k $sha",
    "sha=$(git rev-parse HEAD); uv run --frozen pytest -k $sha",
    "files=$(git diff --name-only); uv run --frozen mypy --strict $files",
    "x=$(date); poetry run -n pytest -k $x",
    "x=$(date); uv run --with foo pytest -k $x",
    "x=$(date); uvx ruff check $x",
]


@pytest.mark.parametrize("command", LAUNCHED_VARIABLE_REFUSED)
def test_a_substitution_variable_after_a_launcher_option_value_is_refused(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", LAUNCHED_VARIABLE_ALLOWED)
def test_a_substitution_variable_after_the_launched_program_is_an_argument(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


# main: the way Claude Code and the plugin run it.


def run_main(
    world: World, payload: object, *extra: str, serve: Path | None = None
) -> subprocess.CompletedProcess[str]:
    arguments = [
        "--profile",
        str(world.profile),
        "--serve",
        str(serve or world.serve),
        "--coven-root",
        str(world.coven),
        *extra,
    ]
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *arguments],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        cwd=world.project,
    )


def bash_payload(world: World, command: str) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(world.project)}


def test_main_allows_with_exit_0_and_no_output(world: World) -> None:
    proc = run_main(world, bash_payload(world, "npm test"))
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


def test_main_refuses_with_exit_2_and_the_text_on_stderr(world: World) -> None:
    proc = run_main(world, bash_payload(world, "opencode db"))
    assert proc.returncode == 2
    assert proc.stdout == ""
    assert proc.stderr.startswith("coven opencode-server-guard: ")
    assert "coven_pm_list" in proc.stderr


def test_main_reads_the_port_from_the_port_file_at_call_time(world: World) -> None:
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:8080/")).returncode == 0
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:43123/")).returncode == 2
    touch(world.serve / "port", "8080\n")
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:8080/")).returncode == 2
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:43123/")).returncode == 0


@pytest.mark.parametrize("content", ["", "abc", "0", "70000", "-5", "4096 4097"])
def test_a_port_file_with_no_valid_port_refuses_every_loopback_port(
    world: World, content: str
) -> None:
    touch(world.serve / "port", content)
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:8080/")).returncode == 2
    assert run_main(world, bash_payload(world, "curl https://example.com/")).returncode == 0
    assert run_main(world, bash_payload(world, "opencode serve stop")).returncode == 2


def test_a_port_file_that_is_a_folder_refuses_every_loopback_port(world: World) -> None:
    (world.serve / "port").unlink()
    (world.serve / "port").mkdir()
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:5173/")).returncode == 2


def test_a_port_file_that_is_not_text_refuses_every_loopback_port(world: World) -> None:
    (world.serve / "port").write_bytes(b"\xff\xfe")
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:5173/")).returncode == 2


def test_no_port_file_counts_as_no_server(world: World) -> None:
    (world.serve / "port").unlink()
    assert run_main(world, bash_payload(world, "curl http://127.0.0.1:5173/")).returncode == 0
    assert run_main(world, bash_payload(world, "curl localhost:8080")).returncode == 0
    assert run_main(world, bash_payload(world, "opencode api x")).returncode == 2
    assert run_main(world, bash_payload(world, "opencode --version")).returncode == 0


@pytest.mark.parametrize("payload", ["", "not json", "[]", "7", '{"tool_name": "Bash"'])
def test_main_refuses_a_payload_it_cannot_parse(world: World, payload: str) -> None:
    proc = run_main(world, payload)
    assert proc.returncode == 2
    assert proc.stderr.startswith("coven opencode-server-guard: ")


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--profile", "p", "--serve", "s"],
        ["--profile", "p", "--coven-root", "c"],
        ["--serve", "s", "--coven-root", "c"],
        ["--profile", "p", "--serve", "s", "--coven-root", "c", "--bogus"],
    ],
)
def test_main_refuses_when_its_arguments_are_missing_or_wrong(
    world: World, arguments: list[str]
) -> None:
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), *arguments],
        input=json.dumps(bash_payload(world, "ls")),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "coven opencode-server-guard" in proc.stderr


def test_main_refuses_when_the_check_itself_fails(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> str | None:
        raise RuntimeError("boom")

    monkeypatch.setattr(guard, "refusal", broken)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(bash_payload(world, "ls"))))
    code = guard.main(
        [
            "--profile",
            str(world.profile),
            "--serve",
            str(world.serve),
            "--coven-root",
            str(world.coven),
        ]
    )
    assert code == 2


# --- brace expansion: one expander (shell_words.brace_words), refused when it cannot tell ---

BRACE_RULE = "a path built from a brace expansion the guard cannot tell"
# A word of 65 members, and one of more than 64 braces that expands to nothing.
PAST_THE_CAP = [
    "touch <project>/f{1..65}",
    "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
    "touch <project>/{a,b,c}{a,b,c}{a,b,c}{a,b,c}",
    "touch <project>/{1..9}{1..9}",
    "touch <project>/" + "{a}" * 65,
    "touch <project>/{a,{b,c}}{a,{b,c}}{a,{b,c}}{a,{b,c}}",
    "echo '<project>/f{1..100}'",
    "bash -c 'touch <project>/f{1..100}'",
    "touch <project>/f{1..$N}",
]
AT_THE_CAP = [
    "touch <project>/f{1..64}",
    "touch <project>/{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}",
    "touch <project>/{a,b,c}{a,b,c}{a,b,c}",
    "touch <project>/" + "{a}" * 64,
    "touch <project>/f{a..e}{01..10}",
]


@pytest.mark.parametrize("command", PAST_THE_CAP)
def test_a_brace_word_the_guard_cannot_tell_is_refused(world: World, command: str) -> None:
    refused = world.call("Bash", "command", command)
    assert refused is not None
    assert BRACE_RULE in refused
    assert "more than 64 words or braces in one word, or a range with a variable" in refused
    assert "write the paths out" in refused


@pytest.mark.parametrize("command", AT_THE_CAP)
def test_a_brace_word_of_64_members_or_braces_is_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


def test_the_refusal_past_the_cap_does_not_depend_on_the_path(world: World) -> None:
    """The guard cannot tell where the words go, so a word past the cap is refused far from every
    protected folder too (it was kept literal, with the rest, past 256 words)."""
    assert world.call("Bash", "command", "touch <project>/f{1..100}") is not None
    assert world.call("Bash", "command", "touch <project>/f{1..30}") is None


# The serve folder's password, written only behind a brace range, step, padding or nested list.
HIDDEN_BY_BRACES = [
    "cat <home>/pro{f..f}ile/state/serve/password",
    "cat <home>/pro{f..f..1}ile/state/serve/password",
    "cat <home>/pro{d..h..2}ile/state/serve/password",
    "cat <home>/pro{g..f}ile/state/serve/password",
    "cat <home>/profile/state/serve/pass{v..w}ord",
    "cat <home>/profile/{x,{s..s}tate}/serve/password",
    "cat <home>/profile/state/serve/{x,{01..02},password}",
    "cat <home>/profile/state/serve/{{01..02},password}",
    "cat <home>/profile/state/serve/{x,{1..5..2},password}",
    "cat <home>/pro{x,{f..f}}ile/state/serve/password",
    "cat <home>/pro{x,{y,{f,g}}}ile/state/serve/password",
    "cat <home>/profile/state/serve/password{,.bak}",
    "cat <home>/profile/state/serve/${x,password}",
    "cat '<home>/pro{x,{f..f}}ile/state/serve/password'",
    "cat <home>/pro\\{f..f\\}ile/state/serve/password",
]


@pytest.mark.parametrize("command", HIDDEN_BY_BRACES)
def test_a_protected_path_hidden_only_by_a_brace_expansion_is_refused(
    world: World, command: str
) -> None:
    refused = world.call("Bash", "command", command)
    assert refused is not None


@pytest.mark.parametrize(
    "command",
    [
        "touch <project>/f{1..3}",
        "touch <project>/f{01..10..3}",
        "touch <project>/{x,{a..c},y}",
        "cat <project>/{x,{a..c}}",
        "cat <project>/README.{md,txt}",
    ],
)
def test_a_range_step_padding_or_nested_list_that_stays_clear_is_allowed(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


def test_a_glob_pattern_is_refused_past_the_cap_and_when_a_range_hides_a_path(
    world: World,
) -> None:
    assert BRACE_RULE in (world.call("Glob", "pattern", "<project>/f{1..65}") or "")
    assert world.call("Glob", "pattern", "<project>/f{1..64}") is None
    assert world.call("Glob", "pattern", "<home>/pro{f..f}ile/state/serve/*") is not None


def test_a_glob_pattern_is_one_word_so_a_blank_in_a_brace_is_a_name(world: World) -> None:
    """`one_word`: the old guard expanded `{a b,state}` in a pattern (a blank is part of a file
    name there); a text cut at blanks would not, and would let the path through."""
    assert world.call("Glob", "pattern", "<profile>/{a b,state}/serve/password") is not None
    assert world.call("Glob", "pattern", "<profile>/{a\tb,state}/serve/password") is not None
    assert world.call("Glob", "pattern", "<project>/{a b,c}/x") is None
    assert world.call("Bash", "command", "touch <project>/{a b,c}") is None


# Guards phase 2, slice 1: a wrapper that leaves no command (`sudo -s`, `doas -s`, `parallel`) runs
# the text it is given as shell, so a body piped into it cannot be told and a body fed to it by a
# here-string or heredoc is checked as shell text.
WRAPPER_BODY_REFUSED = [
    "echo 'opencode db' | sudo -s",
    "echo 'opencode db' | sudo -i",
    "echo 'opencode db' | doas -s",
    "echo 'opencode db' | parallel",
    "echo 'ls' | sudo -s",
    "echo ls | sudo -u me -s",
    "sudo -s <<< 'opencode db'",
    "doas -s <<< 'opencode db'",
    "parallel <<< 'opencode db'",
    "sudo -s <<'EOF'\nopencode db\nEOF",
    "doas -s <<'EOF'\nopencode db\nEOF",
    "parallel <<'EOF'\nopencode db\nEOF",
    "nice -n 5 sudo -s <<< 'opencode db'",
]
WRAPPER_BODY_ALLOWED = [
    "echo 'opencode db' | sudo -u me ls",
    "echo x | sudo -s ls",
    "echo x | doas -u me cat",
    "echo x | nice -n 5 cat",
    "echo x | env",
    "sudo -s <<< 'ls'",
    "doas -s <<'EOF'\nls\nEOF",
    "sudo -u me ls <<< 'opencode db'",
]


@pytest.mark.parametrize("command", WRAPPER_BODY_REFUSED)
def test_a_body_given_to_a_wrapper_that_leaves_no_command_is_read_as_shell(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command)


@pytest.mark.parametrize("command", WRAPPER_BODY_ALLOWED)
def test_a_wrapper_with_a_command_is_judged_on_that_command(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


# Guards phase 2, slice 2: whether a piped command runs its input as shell text is the shared
# `wrapper_commands.runs_stdin_as_commands`, asked on the command's words as written, before this
# guard's own walk. The rule that refuses a piped command named in SHELL_READERS stays beside it.
NAMED_AS_A_SHELL_READER = [
    "echo x | su -c ls",
    "echo x | su --session-command ls",
    "echo x | bash -c ls",
    "echo x | script -qc ls /dev/null",
    "echo x | screen -dmS x ls",
    "echo x | make",
    "echo x | make -C x",
    "echo x | nice -5 sh",
]
# No command after the receiver's options, by the shared test (an unlisted option ends the walk).
READS_ITS_INPUT = [
    "echo x | doas -n ls",
    "echo x | doas -u root -n ls",
    "echo x | doas -L ls",
    "echo x | doas -s ls",
    "echo x | sudo -h h ls",
    "echo x | runuser x",
    "echo x | runuser -u me ls",
    "echo x | doas >out -n ls",
]
# Shapes this guard's own walk reads as no command and the shared test, asked on the words as
# written, does not: `sudo -u x runuser -c ls` (the walk takes runuser's options too) and
# `sudo A=1 -f- -A`. The own rule keeps refusing them.
OWN_WALK_REFUSES = [
    "echo x | sudo -u x runuser -c ls",
    "echo x | sudo -u x runuser -c sh",
    "echo x | sudo -u x runuser -u me -c ls",
    "echo x | sudo A=1 -f- -A",
    "echo x | sudo A=1 -f- -A -u me",
    "echo x | A=1 sudo -u x runuser -c ls",
]
RUNS_AS_SHELL_ALLOWED = [
    "echo x | sudo -u me ls",
    "echo x | sudo -s ls",
    "echo x | doas -u x cat",
    "echo x | nice -5 cat",
    "echo x | nice -n 5 cat",
    "echo x | parallel -j2 echo",
    "echo x | env",
    "echo x | cat",
]


def test_the_piped_names_this_guard_refuses_are_still_refused_whatever_their_options(
    world: World,
) -> None:
    for command in NAMED_AS_A_SHELL_READER:
        assert world.call("Bash", "command", command), command


def test_a_piped_receiver_the_shared_test_reads_as_running_its_input_is_refused(
    world: World,
) -> None:
    for command in READS_ITS_INPUT:
        refused = world.call("Bash", "command", command)
        assert refused is not None, command
        assert "a pipe into a shell cannot be checked" in refused, command


def test_a_pipe_into_what_the_own_walk_reads_as_no_command_is_still_refused(world: World) -> None:
    for command in OWN_WALK_REFUSES:
        assert world.call("Bash", "command", command), command


def test_the_own_rule_refuses_when_the_shared_test_would_not(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard, "_RUNS_STDIN_AS_COMMANDS", lambda _words: False)
    for command in OWN_WALK_REFUSES:
        assert world.call("Bash", "command", command), command
    assert world.call("Bash", "command", "echo x | sudo -s")
    assert world.call("Bash", "command", "echo x | nice -5 sh")


def test_a_receiver_with_a_command_after_its_options_keeps_its_verdict(world: World) -> None:
    for command in RUNS_AS_SHELL_ALLOWED:
        assert world.call("Bash", "command", command) is None, command


def test_the_shared_test_is_asked_on_the_piped_words_as_written(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, ...]] = []

    def record(words: Sequence[str]) -> bool:
        asked.append(tuple(words))
        return False

    monkeypatch.setattr(guard, "_RUNS_STDIN_AS_COMMANDS", record)
    assert world.call("Bash", "command", "echo x | nice -5 cat") is None
    assert ("nice", "-5", "cat") in asked


def test_a_piped_command_the_shared_test_reads_as_running_its_input_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard, "_RUNS_STDIN_AS_COMMANDS", lambda _words: True)
    assert world.call("Bash", "command", "echo x | cat")
    assert world.call("Bash", "command", "cat <<< 'opencode db'")  # a body for a shell
    assert world.call("Bash", "command", "cat < x") is None


def _run_under_the_wrapper(world: World, hooks: Path, command: str, python: dict[str, str]) -> int:
    arguments = [
        *("--profile", str(world.profile), "--serve", str(world.serve)),
        *("--coven-root", str(world.coven)),
    ]
    return subprocess.run(
        [
            "/bin/sh",
            str(hooks / "fail-closed.sh"),
            str(hooks / "opencode_server_guard.py"),
            *arguments,
        ],
        input=json.dumps(bash_payload(world, command)),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **python},
        cwd=world.project,
    ).returncode


def test_a_missing_shell_words_blocks_a_command_string(
    world: World, tmp_path: Path, this_python: dict[str, str]
) -> None:
    """The guard scans every command with shell_words (and the shared test a `-c` string with it,
    which opencode refuses by name when piped): a hooks folder without it blocks `ls`, which the
    intact one allows (hole 1)."""
    broken = tmp_path / "hooks"
    shutil.copytree(HOOKS, broken, ignore=shutil.ignore_patterns("__pycache__"))
    (broken / "shell_words.py").unlink()
    command = "ls"
    assert _run_under_the_wrapper(world, HOOKS, command, this_python) == 0
    assert _run_under_the_wrapper(world, broken, command, this_python) == 2


@pytest.mark.parametrize(
    ("command", "refused"),
    [
        ("runuser x <<< 'opencode db'", True),
        ("doas -n ls <<< 'opencode db'", True),
        ("doas -L ls <<'EOF'\nopencode db\nEOF", True),
        ("runuser x <<< 'ls'", False),
        ("doas -n ls <<< 'ls'", False),
        ("sudo -u me ls <<< 'opencode db'", False),
    ],
)
def test_a_body_given_to_a_receiver_the_shared_test_reads_as_a_shell_is_read_as_shell(
    world: World, command: str, refused: bool
) -> None:
    assert bool(world.call("Bash", "command", command)) is refused


@pytest.fixture
def this_python() -> dict[str, str]:
    """A PATH whose python3 is this interpreter, so the wrapper does not meet an old system one."""
    return {"PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"}


def test_a_wrapper_commands_without_the_shared_reads_its_input_test_blocks(
    world: World, tmp_path: Path, this_python: dict[str, str]
) -> None:
    """The guard reads `runs_stdin_as_commands` when it loads: a `wrapper_commands` that lacks it
    (an older copy beside a newer hook) fails the load, and the wrapper exits 2."""
    broken = tmp_path / "hooks"
    shutil.copytree(HOOKS, broken, ignore=shutil.ignore_patterns("__pycache__"))
    with (broken / "wrapper_commands.py").open("a") as handle:
        handle.write("\ndel runs_stdin_as_commands\n")
    arguments = [
        *("--profile", str(world.profile), "--serve", str(world.serve)),
        *("--coven-root", str(world.coven)),
    ]
    proc = subprocess.run(
        [
            "/bin/sh",
            str(broken / "fail-closed.sh"),
            str(broken / "opencode_server_guard.py"),
            *arguments,
        ],
        input=json.dumps(bash_payload(world, "ls")),
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, **this_python},
        cwd=world.project,
    )
    assert proc.returncode == 2
    assert "coven: opencode-server-guard failed (exit 1); blocking" in proc.stderr


# Guards phase 2, slice 3a, rule 2: the shared test is asked on the words after the shared walk
# (`wrapper_commands.unwrapped`: wrappers, their options, assignments) as well as on the words as
# written, and either saying yes refuses. Only the second question is new, so a verdict only
# moves toward refusing.
READER_BEHIND_A_WRAPPER = [
    "echo 'opencode db' | nice -5 doas -n ls",
    "echo 'opencode db' | A=1 doas -n ls",
    "echo 'opencode db' | sudo -u x doas -n ls",
]
WRAPPED_COMMAND_ALLOWED = [
    "echo 'opencode db' | nice -5 cat",
    "echo 'opencode db' | sudo -u x cat",
]


@pytest.mark.parametrize("command", READER_BEHIND_A_WRAPPER)
def test_a_receiver_that_reads_its_input_behind_a_wrapper_is_refused(
    world: World, command: str
) -> None:
    refused = world.call("Bash", "command", command)
    assert refused is not None, command
    assert "a pipe into a shell cannot be checked" in refused


@pytest.mark.parametrize("command", WRAPPED_COMMAND_ALLOWED)
def test_a_wrapped_command_that_reads_no_input_as_shell_keeps_its_verdict(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


def test_the_shared_test_is_asked_on_the_words_after_the_shared_walk_too(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[str, ...]] = []

    def record(words: Sequence[str]) -> bool:
        asked.append(tuple(words))
        return False

    monkeypatch.setattr(guard, "_RUNS_STDIN_AS_COMMANDS", record)
    assert world.call("Bash", "command", "echo x | nice -5 cat") is None
    assert ("nice", "-5", "cat") in asked
    assert ("cat",) in asked


def test_a_line_of_twenty_thousand_wrapper_words_is_decided_fast(world: World) -> None:
    def line_of(words: int) -> str:
        return "echo 'opencode db' | " + "nice -5 " * words + "cat"

    refused = world.call("Bash", "command", line_of(20_000))
    assert refused is not None
    assert "more than 16 wrappers" in refused
    assert_decided_in_linear_time(lambda line: world.call("Bash", "command", line), line_of, 20_000)


# The final review of slice 3a: a line with a `${` is read by the crude splitter, not the scanner,
# and a compound opened right after a pipe feeds every command inside it there too (rule 1), as it
# does on a line the scanner reads. A newline or a comment after the pipe leaves it open.
CRUDE_PIPE_INTO_A_COMPOUND = [
    "echo 'opencode db' | (sh); echo ${x}",
    "echo 'opencode db' | if true; then sh; fi; echo ${x}",
    "echo 'opencode db' | while read l; do sh; done; : ${x}",
    "echo 'opencode db' | ( (true); sh )",
    "echo 'opencode db' | ( (true); sh ); echo ${x}",
    "echo 'opencode db' | { true; sh; }; echo ${x}",
    "echo 'opencode db' | ! (sh); echo ${x}",
    "echo 'opencode db' | time -p { sh; }; echo ${x}",
    "echo ${x}; echo 'opencode db' | (cat; sh)",
    "echo 'opencode db' |\nsh; echo ${x}",
    "echo 'opencode db' | # c\n(sh); echo ${x}",
    "echo 'opencode db' |& (sh); echo ${x}",
    "echo 'opencode db' |&\nsh; echo ${x}",
    "echo 'opencode db' |& { true; sh; }; echo ${x}",
]
CRUDE_PIPE_NOT_INTO_A_COMPOUND = [
    "echo 'opencode db' | cat; echo ${x}",
    "echo 'opencode db' | cat; (sh); echo ${x}",
    "echo 'opencode db' | cat $(date); sh; echo ${x}",
    "echo ${x}; (sh)",
    "echo ${x} | cat",
    "echo 'opencode db' | cat\nsh; echo ${x}",
    "echo 'opencode db' | cat & (sh); echo ${x}",
    "echo 'opencode db' | cat |& cat; (sh); echo ${x}",
]


@pytest.mark.parametrize("command", CRUDE_PIPE_INTO_A_COMPOUND)
def test_a_pipe_into_a_compound_feeds_it_on_a_line_the_scanner_gave_up_on(
    world: World, command: str
) -> None:
    refused = world.call("Bash", "command", command)
    assert refused is not None, command
    assert "a pipe into a shell cannot be checked" in refused


@pytest.mark.parametrize("command", CRUDE_PIPE_NOT_INTO_A_COMPOUND)
def test_a_compound_no_pipe_opens_stays_allowed_on_a_line_the_scanner_gave_up_on(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


@pytest.mark.parametrize(
    "command",
    [
        "echo 'opencode db' |\nsh",
        "echo 'opencode db' | # c\nsh",
        "echo 'opencode db' |\n\n# c\nsh",
        "echo 'opencode db' |\n{ true; sh; }",
    ],
)
def test_a_newline_or_comment_after_a_pipe_leaves_it_open_for_a_shell(
    world: World, command: str
) -> None:
    refused = world.call("Bash", "command", command)
    assert refused is not None, command
    assert "a pipe into a shell cannot be checked" in refused


@pytest.mark.parametrize(
    "command", ["echo 'opencode db' | cat\nsh", "echo 'opencode db' | cat # c\nsh"]
)
def test_a_shell_after_a_finished_pipeline_stays_allowed(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is None


def test_the_crude_splitter_reads_a_compound_start_through_the_shared_helper(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The compound words are `shell_words`'s (`compound_start`), not a copy beside it."""
    command = "echo 'opencode db' | if true; then sh; fi; echo ${x}"
    assert world.call("Bash", "command", command) is not None
    monkeypatch.setattr(
        guard.hook_support.sibling("shell_words"), "compound_start", lambda *a, **k: (False, False)
    )
    assert world.call("Bash", "command", command) is None


LONG_PIPED_LINES = {
    "commands": lambda n: "echo 'opencode db' | " + "a; " * n + "sh; echo ${x}",
    "parens": lambda n: "echo 'opencode db' | " + "(" * n + "sh" + ")" * n + "; echo ${x}",
    "braces": lambda n: "echo 'opencode db' | " + "{ " * n + "sh; echo ${x}",
    "newlines": lambda n: "echo 'opencode db' |\n" * n + "sh; echo ${x}",
}


@pytest.mark.parametrize("shape", LONG_PIPED_LINES)
def test_a_long_piped_line_the_scanner_gave_up_on_is_decided_fast(world: World, shape: str) -> None:
    assert_decided_in_linear_time(
        lambda line: world.call("Bash", "command", line), LONG_PIPED_LINES[shape], 20_000
    )


# The final review of slice 3a, F3: a shell starter given an explicit shell (`pkexec sh`) starts
# that shell on the piped text. The shared test walks past the starter's options and operands and
# asks about the command it starts, so every guard reads it.
STARTER_GIVEN_A_SHELL = [
    "echo 'opencode db' | pkexec sh",
    "echo 'opencode db' | sg grp sh",
    "echo 'opencode db' | firejail --quiet sh",
    "echo 'opencode db' | nsenter -a sh",
    "echo 'opencode db' | chroot /r sh",
    "echo 'opencode db' | unshare -r bash -s",
    "echo 'opencode db' | chroot /r su",
    "echo 'opencode db' | chroot /r chroot /r",
    "echo 'opencode db' | nice -5 pkexec sh",
    # With a wrapper between the starter and the shell (the re-review of the fix round).
    "echo 'opencode db' | pkexec env sh",
    "echo 'opencode db' | pkexec nice sh",
    "echo 'opencode db' | chroot /r sudo sh",
    "echo 'opencode db' | chroot /r env sh",
    "echo 'opencode db' | chroot /r exec sh",
    "echo 'opencode db' | chroot /r time sh",
    "echo 'opencode db' | sg grp -c sh",
    "echo 'opencode db' | sg grp 'sh -s'",
]
STARTER_GIVEN_A_COMMAND = [
    "echo 'opencode db' | chroot /r ls",
    "echo 'opencode db' | sg grp cat",
    "echo 'opencode db' | pkexec sh script.sh",
    "echo 'opencode db' | chroot /r chroot /r ls",
    "echo 'opencode db' | pkexec env ls",
    "echo 'opencode db' | pkexec nice ls",
    "echo 'opencode db' | chroot /r sudo ls",
    "echo 'opencode db' | chroot /r env ls",
    "echo 'opencode db' | chroot /r time ls",
    "echo 'opencode db' | sg grp -c 'ls -l'",
    "echo 'opencode db' | sg grp 'ls -l'",
]


@pytest.mark.parametrize("command", STARTER_GIVEN_A_SHELL)
def test_a_pipe_into_a_starter_given_a_shell_is_refused(world: World, command: str) -> None:
    refused = world.call("Bash", "command", command)
    assert refused is not None, command
    assert "a pipe into a shell cannot be checked" in refused


@pytest.mark.parametrize("command", STARTER_GIVEN_A_COMMAND)
def test_a_pipe_into_a_starter_given_a_command_that_reads_no_input_as_shell_is_allowed(
    world: World, command: str
) -> None:
    assert world.call("Bash", "command", command) is None


# The final review of slice 3a, F5: `$'...'` is decoded by the one reader of bash's escapes
# (`shell_words.ansi_c_text`), which keeps an escape it does not know as written, as bash does;
# Python's `unicode_escape` warns on one, and a warning is an error under pytest.
def test_an_escape_bash_keeps_as_written_is_no_warning_and_no_refusal(world: World) -> None:
    assert world.call("Bash", "command", r"echo a$'\q'c") is None
    assert world.call("Bash", "command", r"cat a$'\q'c") is None
    assert guard._ansi_c(r"echo a$'\q'c") == r"echo a\qc"


@pytest.mark.parametrize(
    "command",
    [
        r"cat <serve>/pass$'\x77'ord",
        r"cat <serve>/$'\160'assword",
        r"cat <serve>/$'password'",
        r"cat <serve>/pass$'\q\x77'ord",
        r"cat $'<serve>'/pas$'\163'word",
    ],
)
def test_a_name_hidden_in_an_ansi_c_string_is_still_read(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is not None, command


def test_the_bash_reading_of_an_ansi_c_string_is_the_shared_one() -> None:
    shared = guard.hook_support.sibling("shell_words").ansi_c_text
    assert guard._ansi_c(r"echo $'\x70\160'") == "echo " + shared(r"\x70\160")


# The re-review of the fix round: the guard once read `$'...'` with Python's `unicode_escape`, which
# knows `\N{NAME}` and a backslash before a newline; bash knows neither, so a word spelled that way
# is not the name it looks like in bash, yet it was refused. A refusal is never taken back, so the
# guard reads both: bash's text and the old one, and refuses if either one is a name it knows.
LEGACY_ANSI_C_READINGS = [
    "cat $'/proc/1/\\N{LATIN SMALL LETTER E}nviron' | cat",
    "cat /proc/1/$'\\\ne'nviron",
    "cat /proc/1/$'\\\nenviron'",
    "cat $'/proc/1/\\N{LATIN SMALL LETTER E}nviron'",
    "cat /proc/1/$'\\N{LATIN SMALL LETTER E}'nviron",
    "cat /proc/1/$'\\N{LATIN SMALL LETTER E}N{LATIN SMALL LETTER N}viron'",
    "cat /proc/1/en$'\\\nviron' | cat",
]


@pytest.mark.parametrize("command", LEGACY_ANSI_C_READINGS)
def test_a_name_only_the_old_decoder_reads_is_refused_still(world: World, command: str) -> None:
    assert world.call("Bash", "command", command) is not None, command


def test_the_old_reading_of_an_ansi_c_string_is_kept_beside_bashs() -> None:
    text = "cat /proc/1/$'\\N{LATIN SMALL LETTER E}nviron'"
    assert guard._legacy_ansi_c(text) == "cat /proc/1/environ"
    assert guard._ansi_c(text) != guard._legacy_ansi_c(text)
    assert guard._legacy_ansi_c("cat /proc/1/$'\\q'") == "cat /proc/1/\\q"  # no exception


def test_the_old_reading_raises_no_warning_and_never_an_exception(
    recwarn: pytest.WarningsRecorder,
) -> None:
    for text in ("$'\\q'", "$'\\N{NO SUCH NAME}'", "$'\\x'", "$'\\u12'", "$'\\U110000ff'"):
        assert isinstance(guard._legacy_ansi_c(text), str)
    assert not recwarn.list


def test_a_name_the_old_reading_spells_is_read_in_every_place_the_guard_decodes() -> None:
    quoting = guard.Quoting.of("cat /proc/1/$'\\N{LATIN SMALL LETTER E}nviron'")
    assert any("/proc/1/environ" in source for source in quoting.sources)


def test_a_control_escape_is_kept_as_written_not_read_as_a_control_character(world: World) -> None:
    """Bash reads `$'\\cA'` as the byte 1; the guard keeps it as the text `\\cA`, as it did before
    the shared reader, so a word the guard refused for its backslash is refused still."""
    assert guard._ansi_c(r"cat $'\056\x2e\cab'") == r"cat ..\cab"
    assert world.call("Bash", "command", r"cat $'\056\x2e\cab'; echo ${x}") is not None


@pytest.mark.parametrize(
    "unit", ["$'a\\q' ", "$'\\N{LATIN SMALL LETTER E}' ", "$'\\\n' ", "$'" + "\\x41" * 40 + "' "]
)
def test_both_readings_of_a_dollar_quote_string_are_linear_on_a_long_line(unit: str) -> None:
    assert guard._ansi_c_readings("cat " + unit * 40_000)
    assert_decided_in_linear_time(guard._ansi_c_readings, lambda n: "cat " + unit * n, 40_000)


# A path judged where the kernel opens it: one that goes by a process's own link (its folder, its
# root, an open file with more path after it) leads elsewhere for the hook than for the command, so
# it is closed, to read or to write.
OWN_PATH = "write the folder's own path"
# What reaches the password, and the profile's config, from the profile's scratch folder.
CALLS_BY_A_CURRENT_FOLDER = {
    "bash-read": ("Bash", "command", "cat {}/../state/serve/password"),
    "bash-write": ("Bash", "command", "echo x > {}/../config/opencode/opencode.jsonc"),
    "bash-value": ("Bash", "command", "mytool --out={}/../config/a"),
    "bash-move": ("Bash", "command", "cd {}/../state/serve && head password"),
    "bash-list": ("Bash", "command", "ls {}"),
    "Read": ("Read", "file_path", "{}/../state/serve/password"),
    "Grep": ("Grep", "path", "{}/../state/serve"),
    "Glob": ("Glob", "pattern", "{}/../state/serve/*"),
    "Write": ("Write", "file_path", "{}/../config/opencode/opencode.jsonc"),
    "Edit": ("Edit", "file_path", "{}/../config/opencode/opencode.jsonc"),
    "NotebookEdit": ("NotebookEdit", "notebook_path", "{}/../config/a.ipynb"),
}


@pytest.fixture
def scratch(world: World, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The profile's scratch folder, which a session may use; the hook runs in another folder."""
    monkeypatch.chdir(world.project)
    return world.profile / "tmp"


@pytest.mark.parametrize("call", CALLS_BY_A_CURRENT_FOLDER)
@pytest.mark.parametrize("name", SPELLINGS)
def test_a_name_of_the_current_folder_is_closed_to_read_and_to_write(
    world: World, scratch: Path, name: str, call: str
) -> None:
    tool, key, text = CALLS_BY_A_CURRENT_FOLDER[call]
    said = world.call(tool, key, text.format(spellings(world.other)[name]), cwd=scratch)
    assert said is not None
    assert OWN_PATH in said


BY_PROCESS = [
    "cat /proc/self/root<serve>/password",
    "cat /proc/1/root<serve>/password",
    "cat /proc/self/fd/7/../state/serve/password",
    "cat /dev/fd/7/password",
    "cat < /proc/self/cwd/x",
    "cat file:///proc/self/cwd/x",
    "cat /proc/self/{cwd,exe}/x",
    "cat /proc/$$/cwd/x",
    "P=/proc/self; cat $P/cwd/x",
    "bash -c 'cat /proc/self/cwd/x'",
    "echo x | timeout 5 tee /proc/self/cwd/x",
    "env -C /proc/self/cwd ls",
    "git -C /proc/self/cwd status",
    "ls /proc/123/cwd",
    # by a glob, or a set that Python and bash read differently
    "cat /proc/s*/cwd/x",
    "cat /proc/self/cw?/x",
    "cat /proc/self/c[^x]d/x",
    "cat /proc/sel[[:lower:]]/cwd/x",
    "cat <other>/to-c*/x",
    # from a folder the line moves to
    "cd /proc/self && cat cwd/x",
    "cd /dev && cat fd/../cwd/x",
    "cd /pro*/self && cat cwd/x",
    "cd /proc/s* && cat cwd/x",
    # two slashes and a name only the shell knows
    "for d in proc; do cat //$d/self/cwd/x; done",
    # what the walk cannot follow to its end
    "cat <other>/round/x",
    "cat /" + "[a-z]" * 14_000,
    "cd /" + "a/../" * 14_000 + "tmp",
]


@pytest.mark.parametrize("command", BY_PROCESS, ids=lambda command: command[:40])
def test_a_word_by_a_process_link_is_closed_however_it_is_written(
    world: World, command: str
) -> None:
    links(world.other)
    (world.other / "round").symlink_to(world.other / "round")
    assert world.call("Bash", "command", command)


# Closed already by the hook's own reading of the link: the walk must keep them so.
@pytest.mark.parametrize(
    "path", ["/dev/fd/../environ", "/dev/fd/../../1/environ", "/proc/self/task/../environ"]
)
def test_an_environment_by_way_of_the_open_files_is_closed(world: World, path: str) -> None:
    assert world.call("Bash", "command", f"cat {path}")
    assert world.call("Read", "file_path", path)
    assert world.call("Grep", "path", path)


@pytest.mark.parametrize(
    ("tool", "key", "path"),
    [
        ("Bash", "command", "cat <profile>/tmp/to-passwor[^x]"),
        ("Bash", "command", "cat <project>/to-hook[[:lower:]]/deny_secrets.py"),
        ("Read", "file_path", "<profile>/tmp/to-serv[^x]/password"),
        ("Write", "file_path", "<profile>/tmp/to-confi[^x]/opencode"),
    ],
)
def test_a_set_that_matches_a_link_to_a_closed_place_is_closed(
    world: World, tool: str, key: str, path: str
) -> None:
    assert world.call(tool, key, path)


def in_workdir(world: World, workdir: str, cwd: Path) -> str | None:
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "head password", "workdir": workdir},
        "cwd": str(cwd),
    }
    return guard.refusal(payload, world.profile, world.serve, world.coven, world.port)


@pytest.mark.parametrize("name", SPELLINGS)
def test_a_working_folder_by_a_process_link_is_closed(
    world: World, scratch: Path, name: str
) -> None:
    folder = spellings(world.other)[name]
    answers = {
        "workdir": in_workdir(world, f"{folder}/../state/serve", scratch),
        "workdir alone": in_workdir(world, folder, scratch),
        "cwd": world.call("Bash", "command", "ls", cwd=Path(folder)),
        "cwd of a read": world.call("Read", "file_path", "x", cwd=Path(folder)),
    }
    assert [form for form, said in answers.items() if said is None or OWN_PATH not in said] == []


@pytest.mark.parametrize(
    "command",
    [
        *HARMLESS,
        "cat /proc/cpuinfo",
        "cat /proc/self/status",
        "cat /proc/123/cmdline",
        "ls /proc/*/fd",
        "cd /proc/123 && cat status",
        "cat <project>/docs/a.md",
        "echo x > <project>/docs/new.md",
        "cd docs && cat ../notes/a.md",
        "cat do*/a.md",
        # a variable or a regular expression, beside a link to a closed place and one to a process
        "echo $NOPE",
        "for i in a b; do echo $i; done",
        "grep 'to-$' README.md",
        "grep -o '[^,]*$' README.md",
        "grep -o '[^,]*' README.md",
        "sed 's|.*/||' README.md",
        "cd <profile>/tmp && grep '.*/' body.md",
        "sed 's/ *$//' README.md",
        "sed 's/ *$//g' README.md",
        "sed 's/,*$//' README.md",
        "sed 's/to-$//' README.md",
        "sed 's|/.$||' README.md",
        "sed -E 's/[[:space:]]+$//' README.md",
        r"perl -pe 's/\s*$//' README.md",
        "grep -E '.*/.*/x' README.md",
        r"printf $'a\0b'",
        r"printf $'\ud800'",
    ],
)
def test_a_path_by_no_process_link_keeps_its_answer(
    world: World, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    monkeypatch.delenv("NOPE", raising=False)
    touch(world.project / "notes" / "a.md")
    (world.project / "docs").symlink_to("notes")
    (world.project / "to-cwd").symlink_to("/proc/self/cwd")
    assert world.call("Bash", "command", command) is None


@pytest.fixture
def near_home(world: World) -> World:
    """A project right under the home, whose profile is in a hidden folder there, with a link into
    coven and one into the profile."""
    home = world.profile.parent
    profile = home / ".tool" / "profile"
    profile.parent.mkdir()
    world.profile.rename(profile)
    project = home / "app"
    touch(project / "README.md")
    touch(project / "src" / "deep" / "a.py")
    (project / "to-hooks").symlink_to(world.coven / "hooks")
    (project / "to-config").symlink_to(profile / "config")
    return replace(world, profile=profile, serve=profile / "state" / "serve", project=project)


@pytest.mark.parametrize(
    ("folder", "command"),
    [
        ("", "sed 's|.*/.*/||' README.md"),
        ("", "sed 's|.*/||' README.md"),
        ("", "sed 's/ *$//' README.md"),
        ("", "sed 's/ [^,;]*$//' README.md"),
        ("", "sed 's/ [^x]*//' README.md"),
        ("", "sed -E 's/[[:space:]]+$//' README.md"),
        ("", "sed 's/,*$//' README.md"),
        ("", r"perl -pe 's/\s*$//' README.md"),
        ("", "grep -E '.*/.*/x' README.md"),
        ("src", "sed 's|.*/.*/.*/||' a.py"),
        ("src/deep", "sed 's|.*/.*/.*/.*/||' a.py"),
        ("src/deep", "grep -E '.*/.*/.*/.?*/x' a.py"),
        # a slice or a filter: the shell reads `[:`, `[.` and `[=` as a class inside a set only
        ("", "python3 -c 'print(t[:start])'"),
        ("", "python3 -c 'print(max(t)[:40], x)'"),
        ("", "python3 -c 'print([*good[:-1], x])'"),
        ("", "node -e 'console.log([...r.keys()])'"),
        ("", "jq '[.number, .state]' README.md"),
        ("", "jq '[.files[].path]' README.md"),
        ("", "grep -E '[]?s*[=:]s*' README.md"),
    ],
)
def test_a_regular_expression_is_not_read_as_a_way_to_a_closed_place(
    near_home: World, folder: str, command: str
) -> None:
    assert near_home.call("Bash", "command", command, cwd=near_home.project / folder) is None


@pytest.mark.parametrize(
    "command",
    [
        "ls */",
        "ls <project>/*/",
        "ls to-*/",
        "ls to-hook[^x]/",
        "cat to-hook[^x]/deny_secrets.py",
        "cat to-hook[:s]/deny_secrets.py",
        "cat to[-]hook[^[:digit:]]/deny_secrets.py",
        "cat to[-]hook[[:lower:]]/deny_secrets.py",
        "cat to-hook[[=s=]]/deny_secrets.py",
        "ls ../.*/profile/",
        "cat ../.too[^x]/profile/state/serve/password",
    ],
)
def test_a_glob_that_opens_a_closed_folder_stays_closed(near_home: World, command: str) -> None:
    assert near_home.call("Bash", "command", command)


@pytest.mark.parametrize(
    "command",
    [
        "ls */",
        "ls */*/",
        "ls [^x]*/",
        "cat */../x",
        "ls .*/",
        "cd src && cat .*/to-cwd/x",
        "cd src && cat .*/*/x",
        "cat 'end$/x'",
        "cat '[...all]/x'",
        "cat 'pages/[:id]/to-cwd/x'",
    ],
)
def test_a_glob_that_goes_by_a_process_link_stays_closed(world: World, command: str) -> None:
    project = world.other / "app"
    touch(project / "src" / "a.py")
    touch(project / "pages" / "[:id]" / "a.py")
    for name in ("to-cwd", ".to-cwd", "end$", "[...all]", "pages/[:id]/to-cwd"):
        (project / name).symlink_to("/proc/self/cwd")
    said = world.call("Bash", "command", command, cwd=project)
    assert said is not None
    assert OWN_PATH in said


@pytest.mark.parametrize(
    ("tool", "key", "path"),
    [
        ("Read", "file_path", "/proc/cpuinfo"),
        ("Read", "file_path", "/proc/self/status"),
        ("Read", "file_path", "/dev/null"),
        ("Write", "file_path", "/dev/stdout"),
        ("Read", "file_path", "docs/a.md"),
        ("Write", "file_path", "docs/new.md"),
        ("Grep", "path", "docs"),
        ("Glob", "pattern", "docs/*.md"),
    ],
)
def test_a_tool_path_by_no_process_link_keeps_its_answer(
    world: World, tool: str, key: str, path: str
) -> None:
    touch(world.project / "notes" / "a.md")
    (world.project / "docs").symlink_to("notes")
    assert world.call(tool, key, path) is None
    assert in_workdir(world, "docs", world.project) is None


def test_a_missing_path_walk_blocks_the_calls_that_name_a_path(
    world: World, tmp_path: Path, this_python: dict[str, str]
) -> None:
    broken = tmp_path / "hooks"
    shutil.copytree(HOOKS, broken, ignore=shutil.ignore_patterns("__pycache__"))
    (broken / "path_walk.py").unlink()
    assert _run_under_the_wrapper(world, HOOKS, "ls", this_python) == 0
    assert _run_under_the_wrapper(world, broken, "ls", this_python) == 2


CLIMBS = ".*/" * 40


@pytest.fixture
def crowded_tmp(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Put 300 hidden folders in the fixed machine's /tmp (a `.*` enters no other), and return
    their paths."""
    names = [f".d{number}" for number in range(300)]
    monkeypatch.setitem(machine.FOLDERS, "/tmp", dict.fromkeys(names, machine.Kind.FOLDER))
    folders = [f"/tmp/{name}" for name in names]
    for folder in folders:
        monkeypatch.setitem(machine.FOLDERS, folder, {})
    return folders


def test_a_climb_through_a_crowded_tmp_enters_its_folders_and_stays_refused(
    world: World, crowded_tmp: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    listed: set[str] = set()
    scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path: (listed.add(str(path)), scandir(path))[1])
    said = world.call("Bash", "command", f"grep '{CLIMBS}' README.md")
    assert said is not None
    assert OWN_PATH in said
    assert set(crowded_tmp) <= listed


@pytest.mark.usefixtures("crowded_tmp")
@pytest.mark.parametrize(
    "word",
    [
        "[]" * 10_000 + "x",
        "[]" * 60 + "x/",
        "$/" * 2_000,
        CLIMBS,
        "[:" * 1_000,
    ],
    ids=["sets", "sets-in-a-folder", "line-ends", "climbs", "slices"],
)
def test_a_long_run_of_pattern_characters_is_decided_in_time(world: World, word: str) -> None:
    def decide() -> None:
        guard._path_walk().places.cache_clear()  # a hook starts with nothing walked yet
        world.call("Bash", "command", f"grep '{word}' README.md")

    assert best_time(decide) < GUARD_TIMEOUT_SECONDS / 2


@pytest.mark.parametrize("word", ["src/a{}.py", "docs/../a{}.py", "/proc/{}/status", "docs/b{}*"])
def test_a_line_of_many_paths_is_decided_in_linear_time(world: World, word: str) -> None:
    (world.project / "docs").symlink_to("src")

    def line_of(count: int) -> str:
        return "cat " + " ".join(word.format(number) for number in range(count))

    assert world.call("Bash", "command", line_of(100)) is None
    assert_decided_in_linear_time(lambda line: world.call("Bash", "command", line), line_of, 4_000)
