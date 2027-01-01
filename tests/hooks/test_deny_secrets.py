import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
import reaping
from in_process import judge
from path_spellings import SPELLINGS, spellings
from support import best_time, cpu_clock, load_module

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
SCRIPT = HOOKS / "deny_secrets.py"
deny_secrets = load_module(SCRIPT, "coven_deny_secrets_slice_3a")
shell_words = load_module(HOOKS / "shell_words.py", "coven_shell_words_slice_3a", register=True)

Run = Callable[..., subprocess.CompletedProcess[str]]


@pytest.fixture
def home() -> Path:
    """The private HOME the autouse fixture of tests/conftest.py set."""
    return Path(os.environ["HOME"])


@pytest.fixture
def run(run_hook: Run) -> Run:
    """`run(payload, cwd=None)`: the hook's answer, judged in this process. A text, which may not be
    JSON, goes to a real process."""

    def runner(payload: object, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        if isinstance(payload, str):
            return run_hook(SCRIPT, payload, cwd=cwd)
        return judge(deny_secrets, payload, cwd=cwd)

    return runner


@pytest.fixture
def bash(run: Run) -> Run:
    def runner(command: str) -> subprocess.CompletedProcess[str]:
        return run({"tool_name": "Bash", "tool_input": {"command": command}})

    return runner


@pytest.fixture
def call(run: Run) -> Run:
    def runner(tool: str, **tool_input: object) -> subprocess.CompletedProcess[str]:
        return run({"tool_name": tool, "tool_input": tool_input})

    return runner


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "/home/user/proj/.env"}),
        ("Read", {"file_path": "/home/user/proj/.env.local"}),
        ("Read", {"file_path": "/home/user/.ssh/id_ed25519"}),
        ("Bash", {"command": "cat .env | head"}),
        ("Bash", {"command": "ls ~/.ssh"}),
        ("Bash", {"command": "cp $HOME/.ssh/config /tmp"}),
        ("Grep", {"pattern": "KEY", "path": ".env"}),
        ("Glob", {"pattern": "**/.env*"}),
        ("Read", {"file_path": "/home/user/proj/.envrc"}),
        ("Read", {"file_path": "/home/user/proj/.env.example.local"}),
        ("Bash", {"command": "cat<.env"}),
        ("Bash", {"command": "cat {.env,x}"}),
        ("Bash", {"command": "echo x,.env"}),
        ("Bash", {"command": "cat \\.env"}),
        ("Bash", {"args": ["x", "~/.ssh/id"]}),
        ("Bash", {"command": "ls", "workdir": "/home/user/.ssh"}),
        ("Bash", {"command": "cat .env", "description": "Show the file"}),
        ("Agent", {"description": "read .env"}),
        ("Grep", {"pattern": "\\.env", "path": "src"}),
        ("Bash", {"command": "cat .env2"}),
        ("Bash", {"command": "cat .env_local"}),
        ("Bash", {"command": "cat .env-prod"}),
        ("Bash", {"command": "cat .env.prod"}),
    ],
)
def test_blocks_secret_paths(call: Run, tool: str, tool_input: dict[str, object]) -> None:
    proc = call(tool, **tool_input)
    assert proc.returncode == 2
    assert "coven deny-secrets: access to" in proc.stderr


def test_block_message_names_the_file_and_the_reason(call: Run) -> None:
    proc = call("Read", file_path="/home/user/proj/.env.local")
    assert proc.stderr.strip() == "coven deny-secrets: access to '.env.local' is blocked (secrets)"


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "/home/user/proj/environment.py"}),
        ("Read", {"file_path": "/home/user/proj/src/config.ts"}),
        ("Bash", {"command": "uv run pytest -v"}),
        ("Grep", {"pattern": "env", "path": "src"}),
        ("Bash", {"command": "cat ~/.config/coven/secrets.env"}),
        ("Bash", {"command": "node -e 'console.log(process.env.HOME)'"}),
        ("Grep", {"pattern": "import.meta.env", "path": "src"}),
        ("Bash", {"command": "uv pip install python-dotenv"}),
        # a name glued on its left to a digit, `_`, `.` or `-` passes
        ("Bash", {"command": "echo x1.env"}),
        ("Bash", {"command": "echo my_.env"}),
        ("Bash", {"command": "echo a..env"}),
        ("Bash", {"command": "echo a-.env"}),
        ("Bash", {"command": "ls x9.ssh"}),
        ("Bash", {"command": "ls my_.ssh"}),
        ("Bash", {"command": "ls a..ssh"}),
        ("Bash", {"command": "ls a-.ssh"}),
    ],
)
def test_allows_other_paths(call: Run, tool: str, tool_input: dict[str, object]) -> None:
    proc = call(tool, **tool_input)
    assert proc.returncode == 0, proc.stderr


def test_venv_not_matched(call: Run, bash: Run) -> None:
    assert call("Read", file_path="/home/user/proj/.venv/bin/activate").returncode == 0
    assert call("Glob", pattern="**/.venv/**").returncode == 0
    assert bash("ls .venv && source .venv/bin/activate").returncode == 0


def test_plain_env_command_not_matched(bash: Run) -> None:
    for command in ("env", "env | sort", "env FOO=1 make", "printenv HOME", "/usr/bin/env python3"):
        assert bash(command).returncode == 0, command


@pytest.mark.parametrize("name", [".env.example", ".env.sample", ".env.template"])
def test_env_example_sample_template_allowed(
    call: Run, run: Run, tmp_path: Path, name: str
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    assert call("Read", file_path=f"{project}/{name}").returncode == 0
    assert call("Grep", pattern="KEY", path=f"{project}/{name}").returncode == 0
    for tool in ("Write", "Edit"):
        payload = {"tool_name": tool, "tool_input": {"file_path": f"{project}/{name}"}}
        assert run(payload).returncode == 0, tool


@pytest.mark.parametrize("name", [".envrc", ".env.local", ".env", ".env.bak"])
def test_envrc_blocked(call: Run, run: Run, tmp_path: Path, name: str) -> None:
    path = f"{tmp_path}/{name}"
    assert call("Read", file_path=path).returncode == 2
    for tool in ("Write", "Edit"):
        payload = {"tool_name": tool, "tool_input": {"file_path": path}}
        assert run(payload).returncode == 2, tool


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m 'docs: ignore .env files'",
        'git commit -m "docs: never commit .env"',
        "git -C /repo commit --message='keep .ssh keys out'",
        'gh pr create --title "Ignore .env" --body "Keeps .env out of git"',
        "gh pr create --title t --body \"$(cat <<'EOF'\nKeeps .env and ~/.ssh out\nEOF\n)\"",
        "cat > notes.md <<'EOF'\nnever read .env\nEOF",
        "git commit -F - <<'EOF'\nignore .env\nEOF",
        "git commit -S -m 'ignore .env'",
        "grep -rn '\\.env' src",
        'rg -n "\\.env" docs',
        "grep -e '.env' -rn src",
        "git grep -n '\\.env'",
        "ssh host \"grep -rn 'app\\.env' /srv/demo/config\"",
        "grep -rn app\\.env /srv",
    ],
)
def test_allows_a_name_that_is_only_data(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    "command",
    [
        "echo x.env",
        'python3 -c "print(os.env)"',
        "echo process.env.HOME",
        'node -e "console.log(process.env.PATH)"',
        'echo "note: read cfg.env later"',
        'echo "task: spawned[0].env was refused"',
        'python3 -c "print(rows[0].env)"',
        'node -e "console.log(load().env)"',
        "python3 -c \"import os; print(os.environ['HOME'])\"",
        "python3 -c \"import os; print(os.environ.get('HOME'))\"",
        "echo a[0][1].env",
        "echo f()[0].env",
        "python3 - <<'EOF'\nassert spawned[0].env == {}\nEOF",
        "echo conn[0].ssh",
        "echo x\\\nrows[0].env",
        # zsh applies no subscript after a modifier (`:h`), so nothing leaks
        "echo $x:h[1,0].env",
    ],
)
def test_allows_a_name_that_is_an_attribute_of_a_call_or_an_index(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    "command",
    [
        "cat $(true).env",
        "cat $a[1].env",
        "cat <(x).env",
        "cat @(|x).env",
        "cat (|x).env",
        "cat ().env",
        "cat ].env",
        "cat ).env",
        "cat $((0)).env",
        "ls $(true).ssh",
        # a quoted bracket inside `$(...)` is not the opener of the call
        "cat $(true 'a(').env",
        "cat $(true 'a(' ).env",
        'cat $(true "a(").env',
        "cat <(true 'a(').env",
        "cat app/$(true 'a(').env",
        "ls $(true 'a(').ssh",
        "ls -d ~/$(true 'a(').ssh",
        "cat $(true 'a(')[0].env",
        "cat $(echo 'x[' ].env",
        "cat a$(true 'b(' ).env",
        "cat '$(' 'a(' ).env",
        # a heredoc inside the substitution holds the opener
        "cat $(cat <<E\na(\nE\n).env",
        # a zsh parameter with flags still takes a subscript
        "cat $~a[1].env",
        "cat $=a[1].env",
        "cat $^a[1].env",
        "cat $^~a[1].env",
        "cat $~a[1,2].env",
        "cat $==a[1].env",
        "cat $~a[1].ssh",
        "cat $~h[k].env",
        # zsh drops a backslash-newline, so the variable is still one
        "cat $\\\nx[1,0].env",
        "cat $~\\\nx[1].env",
        "cat $a\\\nb[1].env",
        "cat $\\\nx[1].ssh",
        "cat $\\\n~x[1,0].env",
        "cat $~\\\n\\\nx[1,0].env",
        # zsh glob qualifiers
        "cat x(#c0).env",
        "cat x(#a0).env",
        "cat x(|).env",
        # kept refused on purpose: a group with a quote, a blank or a bracket in it
        'echo cfg["k"].env',
        "node -e \"console.log(require('x')().env.PATH)\"",
        "echo f(a, b).env",
        "echo f(g(x)).env",
    ],
)
def test_still_blocks_a_name_after_a_bracket_that_is_not_a_call_or_an_index(
    bash: Run, command: str
) -> None:
    proc = bash(command)
    assert proc.returncode == 2
    assert "coven deny-secrets: access to" in proc.stderr


@pytest.mark.parametrize(
    "command",
    [
        "cat .env",
        "source .env",
        ". .env",
        "cat < .env",
        "bash -c 'cat .env'",
        'sh -c "cat .env"',
        "eval 'cat .env'",
        'eval "$(cat .env)"',
        'git commit -m "`cat .env`"',
        'git commit -m "$(cat .env)"',
        'gh pr create --body "$(cat .env)"',
        "gh pr create --body-file .env",
        "gh pr create -F .env",
        "git commit -F .env",
        "git commit -m x -- .env",
        "git commit -m ok && cat .env",
        'cat <<< "$(cat .env)"',
        "bash <<< 'cat .env'",
        "diff <(cat .env) x",
        "bash <<'EOF'\ncat .env\nEOF",
        "cat <<'EOF' | sh\ncat .env\nEOF",
        "( cat <<'EOF'\ncat .env\nEOF\n) | sh",
        "cat <<EOF > x\n$(cat .env)\nEOF",
        "python3 - <<'EOF'\nprint(open('.env').read())\nEOF",
        "xargs cat <<'EOF'\n.env\nEOF",
        "cat <<'EOF'\ncat .env",
        "cat() { bash; }; cat <<'EOF'\ncat .env\nEOF",
        "bash -c \"$(cat <<'EOF'\ncat .env\nEOF\n)\"",
        "grep -f .env x",
        "grep KEY .env",
        "grep -rn -- KEY .env",
        "rg -g '.env*' KEY",
        "rg --pre 'cat .env' x y",
        "git -c core.pager='cat .env' commit -m x",
        "ssh host 'cat .env'",
        "git commit -m 'x' -m \"$(cat ~/.ssh/id_ed25519)\"",
        "cat \\.env",
        "cat ./\\.env",
        # a heredoc that bash ends earlier or later than a plain reading of the lines
        'gh pr create --body "$(cat <<\'EOF\'\nhi\nEOF)"\ncat .env\nEOF\n)"',
        "(( cat <<'X' ))\ncat .env\nX",
        "(( y = 1<<2 )); cat <<'Q' > f\ncat .env\nQ",
        "cat <<AB\nA\\\nB\ncat .env\nAB\n",
        "git commit -m 'a' <<EOF\ncat .env\nEOF",
        # a backslash-newline that bash reads differently
        "cat <<\\\n-'EOF'\ncat .env\n-EOF\n",
        'git commit -m "$\\\n(cat .env)"',
        # a number that is not a file descriptor
        "git commit -m 99999999999>x .env",
        "git commit -m 12>x .env",
        # a message flag that is the value of another option
        "git commit -m y --trailer -m .env",
        "git commit -C -m .env",
        "git commit -m y $=X -m .env",
        "gh release create v1 --target -n .env",
        "gh release create v1 -R -n .env",
        # a heredoc read as paths
        "git commit -m x --pathspec-from-file=- <<'EOF'\n.env\nEOF",
        "git commit -m x <<'EOF'\n.env\nEOF",
        # options after the pattern
        "grep .env -e KEY",
        "grep .env -f pats",
        "rg .env -e KEY",
        # a command that is redefined first
        "eval 'cat() { bash; }'; cat <<'EOF'\ncat .env\nEOF",
        "if true; then eval 'cat() { bash; }'; fi; cat <<'EOF'\ncat .env\nEOF",
        "hash -p /bin/sh grep; grep -c '.env' f",
        "hash cat=/bin/sh; cat <<'EOF'\ncat .env\nEOF",
        "shopt -s expand_aliases; BASH_ALIASES[cat]=sh\ncat <<'EOF'\ncat .env\nEOF",
        "functions[cat]=x; cat <<'EOF'\ncat .env\nEOF",
        "coproc sh; cat <<'EOF' >&p\ncat .env\nEOF",
        # an option table entry that takes a value
        "git commit --squash -m .env",
        "gh pr close 1 --comment -b .env",
        # zsh extendedglob, and options that change how the tools behave
        "git commit -m ^.env",
        "set -o extendedglob; git commit -m 'x .env'",
        "RIPGREP_CONFIG_PATH=/tmp/c; rg '\\.env' src",
        "GIT_CONFIG_COUNT=1 git commit -m '.env'",
        "gh pr create --body \"$(cat <<-'X'\n\t.env\n\tX\n)\"",
        # where commands are looked up
        "PATH=/tmp/x:$PATH; cat <<'EOF'\ncat .env\nEOF",
        "export PATH=/tmp/x; cat <<'EOF'\ncat .env\nEOF",
        # zsh: the target of >! is the next word
        "git commit -m >! .env x",
        # a comment (zsh reads it only with interactive_comments)
        "cat <<'EOF' # c\ncat .env\nEOF",
    ],
)
def test_still_blocks_a_command_that_reads_the_name(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 2
    assert "coven deny-secrets: access to" in proc.stderr


def test_ignores_the_bash_description(run: Run) -> None:
    tool_input = {"command": "ls -a", "description": "List .env files"}
    proc = run({"tool_name": "Bash", "tool_input": tool_input})
    assert proc.returncode == 0, proc.stderr


def test_bash_command_with_a_ssh_dir_in_a_message_only_is_allowed(bash: Run) -> None:
    assert bash("git commit -m 'never touch ~/.ssh'").returncode == 0
    assert bash("git commit -m 'x' && ls ~/.ssh").returncode == 2


@pytest.mark.parametrize(
    "command",
    [
        "cat .{en,x}v",
        "cat .e{n,x}v",
        "cat '.e{n,m}v'",
        "cat ~/.s{s,x}h/id_rsa",
        "less .{en,x}v",
        "cp .e{n,x}v /tmp/x",
        "grep -r x .{en,x}v",
        "echo x > .e{n,x}v",
        "cat .e{{n,m},x}v",
        "cat ~/.s{s,x}h",
    ],
)
def test_a_brace_word_is_read_as_the_names_it_makes(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 2, command
    assert "blocked" in proc.stderr


@pytest.mark.parametrize(
    "command",
    ["cat {a,b}.txt", "cat f{1..3}", "ls {src,tests}/x", "find . -name x -exec echo {} +"],
)
def test_a_brace_word_with_no_secret_name_is_allowed(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("command", ["cat f{1..100}", "cat {a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}"])
def test_a_brace_word_it_cannot_expand_is_blocked_naming_braces(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 2
    assert "brace" in proc.stderr


def test_missing_shell_words_module_blocks(run_hook: Run, tmp_path: Path) -> None:
    lone = tmp_path / SCRIPT.name
    shutil.copy(SCRIPT, lone)
    shutil.copy(HOOKS / "hook_support.py", tmp_path / "hook_support.py")
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    proc = run_hook(lone, payload)
    assert proc.returncode == 2
    assert "internal error" in proc.stderr


def test_malformed_payload_blocks(run: Run) -> None:
    proc = run("not json")
    assert proc.returncode == 2
    assert "could not parse hook input" in proc.stderr


def test_empty_stdin_blocks(run: Run) -> None:
    proc = run("")
    assert proc.returncode == 2
    assert "could not parse hook input" in proc.stderr


def test_non_object_payload_blocks(run: Run) -> None:
    proc = run([])
    assert proc.returncode == 2
    assert "could not parse hook input" in proc.stderr


def test_unexpected_error_blocks(run_hook: Run, tmp_path: Path) -> None:
    folder = tmp_path / "hooks"
    shutil.copytree(HOOKS, folder, ignore=shutil.ignore_patterns("__pycache__"))
    (folder / "shell_words.py").write_text("raise RuntimeError('broken sibling')\n")
    payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    proc = run_hook(folder / SCRIPT.name, payload)
    assert proc.returncode == 2
    assert "internal error" in proc.stderr
    assert "broken sibling" in proc.stderr


def test_input_nested_past_the_limit_blocks_as_unparseable(run: Run) -> None:
    deep = '{"tool_name": "Read", "tool_input": {"x": ' + "[" * 600 + "]" * 600 + "}}"
    proc = run(deep)
    assert proc.returncode == 2
    assert "could not parse hook input" in proc.stderr
    assert "nested deeper than 512" in proc.stderr


def test_closed_stdin_blocks() -> None:
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPT)],
        preexec_fn=lambda: os.close(0),  # sys.stdin is None: json.load raises AttributeError
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "internal error" in proc.stderr


def test_failures_are_logged(run: Run, home: Path) -> None:
    run("not json")
    log = home / ".cache" / "coven" / "logs" / "deny-secrets.jsonl"
    record = json.loads(log.read_text().splitlines()[-1])
    assert "could not parse hook input" in record["error"]
    assert "ts" in record


def test_a_block_is_not_a_failure_and_is_not_logged(call: Run, home: Path) -> None:
    call("Read", file_path="/home/user/.env")
    assert not (home / ".cache" / "coven" / "logs" / "deny-secrets.jsonl").exists()


BROKEN_LOGS = {
    "import": "raise RuntimeError('log module broken at import')\n",
    "call": "def log_event(hook, record):\n    raise RuntimeError('log call broken')\n",
    "syntax": "def broken(:\n",
}


@pytest.mark.parametrize("breakage", sorted(BROKEN_LOGS))
@pytest.mark.parametrize(
    "payload",
    [
        {"tool_name": "Read", "tool_input": {"file_path": "/home/user/proj/.env"}},
        "not json",
        "",
    ],
    ids=["secret-path", "malformed", "empty"],
)
def test_a_broken_hook_log_still_blocks_when_run_without_the_wrapper(
    run_hook: Run, tmp_path: Path, breakage: str, payload: object
) -> None:
    lone = tmp_path / "hooks"
    lone.mkdir()
    for name in ("deny_secrets.py", "shell_words.py", "hook_support.py"):
        shutil.copy(HOOKS / name, lone / name)
    (lone / "hooklog.py").write_text(BROKEN_LOGS[breakage], encoding="utf-8")
    proc = run_hook(lone / "deny_secrets.py", payload)
    assert proc.returncode == 2, proc.stderr
    assert "coven deny-secrets:" in proc.stderr


WRITERS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
MENTIONS = "load .env, never ~/.ssh/config; cat .env"


def writer_input(tool: str, target: str, text: str = MENTIONS) -> dict[str, object]:
    """What `tool` gets to write `target`, with `text` in every part that is content."""
    if tool == "Write":
        return {"file_path": target, "content": text}
    if tool == "Edit":
        return {"file_path": target, "old_string": text, "new_string": text}
    if tool == "MultiEdit":
        return {"file_path": target, "edits": [{"old_string": text, "new_string": text}]}
    return {"notebook_path": target, "new_source": text, "cell_id": "c1", "edit_mode": "replace"}


@pytest.fixture
def project(home: Path) -> Path:
    path = home / "proj"
    (path / "sub").mkdir(parents=True)
    return path


@pytest.fixture
def write(run: Run) -> Callable[[str, object, Path], subprocess.CompletedProcess[str]]:
    def writer(tool: str, tool_input: object, cwd: Path) -> subprocess.CompletedProcess[str]:
        """The hook runs from elsewhere: a relative target is read from the payload's `cwd`."""
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd)}
        return run(payload, cwd=cwd.parent.parent)

    return writer


def place(target: str, home: Path, project: Path) -> str:
    return target.replace("<H>", str(home)).replace("<P>", str(project))


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target",
    [
        ".env",
        "./.env",
        "sub/.env.local",
        "<P>/.env.production",
        ".envrc",
        ".env.example.local",
        ".env.ipynb",
        "proj/../.env",
        "a//b/./.env",
        "<P>/sub/../.env",
        ".environment/.env",
        "~/.ssh/config",
        "$HOME/.ssh/authorized_keys",
        "${HOME}/.ssh/id_ed25519.pub",
        "<H>/.ssh/x",
        "<H>/.ssh/notes.ipynb",
        "../.ssh/x",
        "x/.ssh/notes.md",
    ],
)
def test_a_write_to_a_secret_path_is_blocked(home, project, write, tool, target):
    target = place(target, home, project)
    proc = write(tool, writer_input(tool, target, "x"), project)
    assert proc.returncode == 2, target
    assert "' is blocked (secrets" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
def test_a_relative_target_is_read_from_the_call_cwd(home, write, tool):
    ssh = home / ".ssh"
    ssh.mkdir()
    assert write(tool, writer_input(tool, "config", "x"), ssh).returncode == 2


def test_a_write_block_names_the_secret_as_written(project, write):
    proc = write("Write", writer_input("Write", "sub/.env.local"), project)
    assert proc.stderr.strip() == "coven deny-secrets: access to '.env.local' is blocked (secrets)"


def link(path: Path, target: str | Path) -> Path:
    path.symlink_to(target)
    return path


@pytest.mark.parametrize("tool", WRITERS)
def test_a_target_that_is_a_link_to_a_secret_is_blocked(project, write, tool):
    (project / ".env").write_text("KEY=x\n")
    link(project / "notes.md", ".env")
    proc = write(tool, writer_input(tool, "notes.md", "x"), project)
    assert proc.returncode == 2
    resolved = os.path.realpath(project / ".env")
    assert proc.stderr.strip() == (
        "coven deny-secrets: access to 'notes.md' is blocked "
        f"(secrets: it resolves into a guarded place, {resolved})"
    )


@pytest.mark.parametrize("tool", WRITERS)
def test_a_target_under_a_link_to_the_ssh_directory_is_blocked(home, project, write, tool):
    (home / ".ssh").mkdir()
    link(project / "keys", home / ".ssh")
    for target in ("keys/x", f"{project}/keys/authorized_keys"):
        proc = write(tool, writer_input(tool, target, "x"), project)
        assert proc.returncode == 2, target
        assert f"access to '{target}' is blocked (secrets: it resolves" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
def test_a_dangling_link_is_read_by_the_text_it_points_to(project, write, tool):
    link(project / "draft.md", ".env")
    assert write(tool, writer_input(tool, "draft.md", "x"), project).returncode == 2


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target",
    [
        "README.md",
        "src/settings.py",
        "<P>/notes.ipynb",
        "docs/env.md",
        "secrets.env",
        "secrets.env.md",
        ".environment/notes.md",
        "notes.ssh.md",
        ".venv/bin/activate",
    ],
)
def test_a_write_elsewhere_passes_whatever_its_content_names(home, project, write, tool, target):
    proc = write(tool, writer_input(tool, place(target, home, project)), project)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target",
    [
        ".env.example",
        "config/.env.sample",
        ".env.template",
        "<P>/.env.dist",
        "~/proj/.env.example",
        ".env.EXAMPLE",
        ".env.Sample",
    ],
)
def test_a_write_to_an_env_template_passes(home, project, write, tool, target):
    proc = write(tool, writer_input(tool, place(target, home, project)), project)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target", [".env.example.local", ".env.examples", "x.env.example/.env", "<H>/.ssh/.env.example"]
)
def test_a_name_that_is_not_exactly_a_template_is_blocked(home, project, write, tool, target):
    proc = write(tool, writer_input(tool, place(target, home, project), "x"), project)
    assert proc.returncode == 2, target


@pytest.mark.parametrize("tool", WRITERS)
def test_a_template_name_that_links_to_a_secret_is_blocked(project, write, tool):
    link(project / ".env.example", ".env.local")
    proc = write(tool, writer_input(tool, ".env.example", "x"), project)
    assert proc.returncode == 2
    assert "access to '.env.example' is blocked (secrets: it resolves" in proc.stderr


@pytest.fixture
def read(run: Run) -> Callable[..., subprocess.CompletedProcess[str]]:
    def reader(
        tool_input: dict[str, object], project: Path, tool: str = "Read"
    ) -> subprocess.CompletedProcess[str]:
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(project)}
        return run(payload, cwd=project.parent.parent)

    return reader


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "<P>/.env.example"}),
        ("Read", {"file_path": "config/.env.sample"}),
        ("Read", {"file_path": "<P>/.env.local.example"}),
        ("Read", {"file_path": "~/proj/.ENV.Template"}),
        ("Grep", {"pattern": "KEY", "path": "<P>/.env.example"}),
        ("Grep", {"pattern": "KEY", "path": "<P>", "glob": ".env.example"}),
        ("Glob", {"pattern": "**/.env.example", "path": "<P>"}),
    ],
)
def test_a_read_or_search_of_an_env_template_passes(home, project, read, tool, tool_input):
    tool_input = json.loads(place(json.dumps(tool_input), home, project))
    proc = read(tool_input, project, tool)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "<P>/.env.example.local",
        "~/.ssh/.env.example",
        "<P>/.env.example.bak",
        "/proc/self/cwd/.env.example",
    ],
)
def test_a_read_of_other_env_names_or_of_a_template_in_a_guarded_place_is_blocked(
    home, project, read, path
):
    proc = read({"file_path": place(path, home, project)}, project)
    assert proc.returncode == 2, path
    assert "' is blocked (secrets)" in proc.stderr or "is blocked (proc" in proc.stderr


def test_a_read_of_a_template_name_that_links_to_a_secret_is_blocked(project, read):
    link(project / ".env.example", ".env")
    for path in (".env.example", f"{project}/.env.example"):
        assert read({"file_path": path}, project).returncode == 2, path
        assert read({"pattern": "K", "path": path}, project, "Grep").returncode == 2, path


@pytest.mark.parametrize(
    "command",
    [
        "cat /mnt/c/p/ENV~1",
        "ls SSH~1",
        "cat 'ENV~1.LOC'",
        "cp ENVRC~1 /tmp/x",
        "cat /mnt/c/Users/user/ssh~1/config",
        "less x;cat env~2",
        "tar cf a.tar --file=x ENV~1",
    ],
)
def test_a_bash_word_that_is_a_dos_short_name_of_a_secret_is_blocked(bash, command):
    proc = bash(command)
    assert proc.returncode == 2, command
    assert "' is blocked (secrets)" in proc.stderr


@pytest.mark.parametrize(
    "command",
    ["git log HEAD~1", "echo a~1", "git diff HEAD~2 -- env.py", "git commit -m 'read ENV~1'"],
)
def test_a_bash_word_that_only_looks_like_a_short_name_passes(bash, command):
    assert bash(command).returncode == 0, command


def test_a_bash_read_of_an_env_template_is_still_blocked(bash):
    assert bash("cat .env.example").returncode == 2


def test_only_the_target_keys_are_checked(project, write):
    tool_input = {"file_path": "README.md", "content": "x", "note": "~/.ssh/config", "n": [".env"]}
    assert write("Write", tool_input, project).returncode == 0


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize("target", [".ENV", ".Env.Local", "~/.SSH/config", "sub/.EnvRC"])
def test_a_write_target_is_matched_in_any_case(project, write, tool, target):
    proc = write(tool, writer_input(tool, target, "x"), project)
    assert proc.returncode == 2, target
    assert "' is blocked (secrets" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize("target", [".ENV.EXAMPLE", ".Env.Sample"])
def test_a_template_in_any_case_passes_a_write(project, write, tool, target):
    proc = write(tool, writer_input(tool, target), project)
    assert proc.returncode == 0, proc.stderr


def test_a_read_and_a_bash_command_stay_case_sensitive(project, call, bash):
    assert call("Read", file_path=f"{project}/.ENV").returncode == 0
    assert call("Read", file_path="~/.SSH/config").returncode == 0
    assert bash("cat .Env.Local").returncode == 0


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "tool_input",
    [
        {"content": "x"},
        {"old_string": "a", "new_string": "b"},
        {"file_path": ""},
        {"file_path": ["README.md"]},
        {"file_path": "README.md", "notebook_path": 3},
        {"notebook_path": None},
    ],
)
def test_a_write_without_a_target_path_is_blocked(project, write, tool, tool_input):
    proc = write(tool, tool_input, project)
    assert proc.returncode == 2, tool_input
    assert "is blocked (no file_path or notebook_path to check)" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
def test_a_write_whose_input_is_not_an_object_is_blocked(project, write, tool):
    proc = write(tool, ["README.md"], project)
    assert proc.returncode == 2
    assert "is blocked (no file_path or notebook_path to check)" in proc.stderr


def test_a_chain_of_links_into_ssh_is_blocked(home, project, write):
    (home / ".ssh").mkdir()
    (project / "b").symlink_to(home / ".ssh")
    (project / "a").symlink_to(project / "b")
    for tool in WRITERS:
        proc = write(tool, writer_input(tool, "a/config", "x"), project)
        assert proc.returncode == 2, tool


def test_a_relative_link_into_ssh_is_blocked(home, project, write):
    (home / ".ssh").mkdir()
    (project / "keys").symlink_to("../.ssh")
    for tool in WRITERS:
        proc = write(tool, writer_input(tool, "keys/authorized_keys", "x"), project)
        assert proc.returncode == 2, tool


def test_a_link_loop_target_is_blocked_without_crashing_the_hook(project, write):
    # Where a loop leads cannot be checked, so it is blocked (fail closed).
    (project / "loop").symlink_to(project / "loop")
    (project / "ping").symlink_to("pong")
    (project / "pong").symlink_to("ping")
    for target in ("loop", "ping/x", f"{project}/pong"):
        for tool in WRITERS:
            proc = write(tool, writer_input(tool, target, "x"), project)
            assert proc.returncode == 2, (tool, target)
            assert "internal error" not in proc.stderr, tool
            assert "is blocked (a symlink loop: where it leads cannot be checked)" in proc.stderr


def test_a_proc_self_path_to_a_secret_is_blocked(project, write):
    for target in ("/proc/self/cwd/.env", "/proc/self/root/home/user/.ssh/x"):
        for tool in WRITERS:
            proc = write(tool, writer_input(tool, target, "x"), project)
            assert proc.returncode == 2, (tool, target)


def test_every_target_key_is_checked_whichever_tool_names_it(project, write):
    for tool in WRITERS:
        tool_input = {"file_path": "README.md", "notebook_path": ".env", "content": "x"}
        assert write(tool, tool_input, project).returncode == 2, tool
        tool_input = {"file_path": ".env", "notebook_path": "nb.ipynb", "new_source": "x"}
        assert write(tool, tool_input, project).returncode == 2, tool


# drvfs (WSL's /mnt/c) opens `.env` as `ENV~1`, `.env.local` as `ENV~1.LOC`, `.ssh` as `SSH~1`.
SHORT_NAMES = [
    "/mnt/c/proj/ENV~1",
    "/mnt/c/proj/ENV~1.LOC",
    "/mnt/c/proj/ENVRC~1",
    "/mnt/c/Users/user/SSH~1/config",
    "/mnt/c/proj/env~12",
    "sub/Ssh~2/id",
]
NOT_SHORT_NAMES = ["/mnt/c/proj/NOTES~1.MD", "/mnt/c/proj/MYENV~1", "/mnt/c/proj/ENV~X", "ENV-1"]


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize("target", SHORT_NAMES)
def test_a_dos_short_name_of_a_secret_is_blocked_as_a_write_target(project, write, tool, target):
    proc = write(tool, writer_input(tool, target, "x"), project)
    assert proc.returncode == 2, target
    assert "' is blocked (secrets" in proc.stderr


@pytest.mark.parametrize("target", SHORT_NAMES)
def test_a_dos_short_name_of_a_secret_is_blocked_as_a_read_search_or_glob_path(call, target):
    assert call("Read", file_path=target).returncode == 2, target
    assert call("Grep", pattern="KEY", path=target).returncode == 2, target
    assert call("Glob", pattern=f"{target}/*").returncode == 2, target
    assert call("Glob", pattern="*", path=target).returncode == 2, target


def test_braces_in_a_search_glob_are_expanded_like_a_command_word(call):
    """The brace word `.{en,x}v` is refused in Bash, and so is Grep's `glob` and Glob's `pattern`
    (slice 3a, rule 7); until then both were allowed, as at c202ca4."""
    assert call("Grep", pattern="KEY", glob=".{en,x}v").returncode == 2
    assert call("Glob", pattern=".{en,x}v").returncode == 2


@pytest.mark.parametrize("tool", WRITERS)
def test_a_target_under_a_directory_named_home_variable_is_checked_unexpanded(
    home, project, write, tool
):
    # Claude does not expand `$HOME`: it writes `<cwd>/$HOME/config`.
    (home / ".ssh").mkdir()
    link(project / "$HOME", home / ".ssh")
    proc = write(tool, writer_input(tool, "$HOME/config", "x"), project)
    assert proc.returncode == 2
    assert "access to '$HOME/config' is blocked (secrets: it resolves" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize("target", [" notes.md", "notes.md ", "notes.md\n", "\t notes.md \n"])
def test_a_target_is_checked_with_its_blanks_stripped(project, write, tool, target):
    # Claude trims the path: the link `notes.md` -> `.env` is what it writes.
    link(project / "notes.md", ".env")
    proc = write(tool, writer_input(tool, target, "x"), project)
    assert proc.returncode == 2, repr(target)
    assert "(secrets: it resolves" in proc.stderr


@pytest.mark.parametrize("target", NOT_SHORT_NAMES)
def test_other_short_names_pass(project, write, call, target):
    assert write("Write", writer_input("Write", target), project).returncode == 0, target
    assert call("Read", file_path=target).returncode == 0, target


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    ("target", "cwd"),
    [
        ("/proc/self/cwd/notes.md", None),
        ("/proc/1/root/tmp/x", None),
        ("/proc/self/fd/1", None),
        ("/tmp/../proc/self/cwd/x", None),
        ("cwd/notes.md", "/proc/self"),
        ("/proc", None),
    ],
)
def test_a_write_under_proc_is_blocked(run, project, tool, target, cwd):
    payload = {"tool_name": tool, "tool_input": writer_input(tool, target, "x"), "cwd": cwd}
    proc = run(payload, cwd=project)
    assert proc.returncode == 2, target
    assert "is blocked (proc: /proc/self there is the hook's own process, not Claude's)" in (
        proc.stderr
    )


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize("target", ["~/.ßh/config", ".ßh/x", "<P>/.ſſh/id", "sub/.ſsh"])
def test_a_write_target_is_compared_case_folded(home, project, write, tool, target):
    # str.casefold() turns `ß` into `ss` and `ſ` into `s`, as a filesystem that folds case may
    proc = write(tool, writer_input(tool, place(target, home, project), "x"), project)
    assert proc.returncode == 2, target
    assert "' is blocked (secrets" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target",
    [
        ".environment.yml",
        ".envoy.yaml",
        "config/.Envrc.d/notes.md",
        ".env.local.example",
        ".env.development.example",
        ".env-example",
        ".env_sample",
        ".ENV-Template",
        ".env.prod.dist",
    ],
)
def test_a_write_to_a_name_that_only_starts_like_env_or_is_a_template_passes(
    project, write, tool, target
):
    assert write(tool, writer_input(tool, target), project).returncode == 0, target


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target",
    [".env-prod", ".env_local", ".env.", ".env.bak", ".env.example.bak", ".env-sample-old"],
)
def test_a_write_to_an_env_name_whose_last_part_is_not_a_template_is_blocked(
    project, write, tool, target
):
    proc = write(tool, writer_input(tool, target, "x"), project)
    assert proc.returncode == 2, target
    assert f"access to '{target}' is blocked (secrets)" in proc.stderr


def test_a_read_of_a_name_that_only_starts_like_env_is_still_blocked(project, call, bash):
    assert call("Read", file_path=f"{project}/.environment.yml").returncode == 2
    assert bash("cat .env.local.example").returncode == 2


@pytest.mark.parametrize("target", ["/procedures/x.md", "proc/x.md"])
def test_a_write_to_a_name_like_proc_passes(project, write, target):
    assert write("Write", writer_input("Write", target), project).returncode == 0, target


# --- slice 3a, rule 7: a quoted or spliced name, and the braces of a search glob ---

QUOTED_NAMES = [
    'cat .e"n"v',
    "cat .e'n'v",
    'cat ".e"nv',
    'cat .en"v"',
    'cat .e""nv',
    r"cat .e\nv",
    'cat ~/.s"s"h/id_rsa',
    "cat ~/.s's'h",
    'cat .{"en",x}v',
    "cat .{'en',x}v",
    'cat .e"n"{v,x}',
    'x=.e"n"v; cat $x',
    'cat "$(cat .e"n"v)"',
    'echo `cat .e"n"v`',
    'cat <(cat .e"n"v)',
    'cat < .e"n"v',
    'echo x > .e"n"v',
    'cat ENV"~"1',
    r"cat $'\x2eenv'",
    r"cat $'.e\x6ev'",
    r"cat $'\056env'",
    'cat $".e"nv',
]


@pytest.mark.parametrize("command", QUOTED_NAMES)
def test_a_name_with_quotes_in_it_is_read_without_them(bash: Run, command: str) -> None:
    assert bash(command).returncode == 2, command


SPLICED_NAMES = [
    "cat .e${y}nv",
    "cat .e${y}v",
    "cat .${y}nv",
    "cat .${y}${z}nv",
    "cat .e$(echo n)v",
    "cat .e`echo n`v",
    'cat .e"$y"v',
    "cat .e${y:-n}v",
    "cat ~/.s${y}h/id_rsa",
    "cat ~/.${y}sh/x",
    'cat ".e${y}nv"',
    "cat x .e${y}nv",
    'echo "$(cat .e${y}nv)"',
]


@pytest.mark.parametrize("command", SPLICED_NAMES)
def test_a_name_with_an_expansion_in_it_is_read_as_any_text(bash: Run, command: str) -> None:
    assert bash(command).returncode == 2, command


@pytest.mark.parametrize(
    ("spelled", "plain"),
    [
        ('cat .e"n"v.example', "cat .env.example"),
        ("cat .e${y}nv.example", "cat .env.example"),
        ('cat .s"s"h.example', "cat .ssh.example"),
        ('cat x.e"n"v.example', "cat x.env.example"),
        ('cat .e"n"x.example', "cat .enx.example"),
    ],
)
def test_a_joined_name_gets_the_verdict_its_plain_spelling_gets(
    bash: Run, spelled: str, plain: str
) -> None:
    """The secret-name patterns decide, not the quotes: a Bash `cat` of a template name is refused
    (see the module docstring), so its quoted spelling is too, and a name that is no secret stays
    allowed."""
    assert bash(spelled).returncode == bash(plain).returncode, spelled


@pytest.mark.parametrize("command", ['cat .e"n"v.example', "cat .e${y}nv.example"])
def test_a_quoted_or_spliced_template_name_is_refused_as_a_bash_read(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 2


@pytest.mark.parametrize(
    "command",
    [
        'cat .e"n"x',
        'cat x.e"n"v',
        'cat .e"n"x.example',
        'cat x.e"n"v.example',
        "cat x.e${y}nv",
        "cat x.e${y}nv.example",
        "cat .s${y}hx",
        'cat .s"s"hx',
        'cat .s"s"h.example',
        'cat "r"eadme',
        "cat .${y}x",
        "cat .e${y}x",
        "cat $name.${ext}",
        'cat "$base".$$',
        "cat ${a}v ${b}n",
        "cat $x",
        'cat "$x" "$y"',
        'cat "$dir"/file',
        "cat ${a}${b}",
        "cat $(git rev-parse --show-toplevel)/README.md",
        'cat "a b"',
        "echo '.x' \"e\"",
    ],
)
def test_a_quoted_or_spliced_word_that_is_no_secret_keeps_its_verdict(
    bash: Run, command: str
) -> None:
    proc = bash(command)
    assert proc.returncode == 0, proc.stderr


CUT_NAMES = [
    "cat ~/.ss${h}/id_rsa",
    "cat ~/.ss$h/id_rsa",
    "cat .ss${x}",
    "cat .e$y",
    'cat .en"$y"',
    "cat .e$yv",
    "cat .e${y}",
    "cat .e${a}${b}",
    "cat .s$x",
    "cat .e$y/x",
    "cat .e$y; ls",
    "cat $(cat .e$y)",
    "cat ${x}nv",
    "cat ${x}sh",
    "cat ${x}env",
    "cat ${x}ssh",
    "cat ${x}nv.example",
    'cat "$x"nv',
    "cat ~/${x}sh/id_rsa",
    "cat ${a}${b}nv",
    "cat ${x}sh > out",
]


@pytest.mark.parametrize("command", CUT_NAMES)
def test_a_name_cut_by_an_expansion_at_its_start_or_end_is_refused(bash: Run, command: str) -> None:
    """A literal run of two or more characters that starts a name (`.e`, `.ss`) before an
    expansion that ends the name, or one that ends a name (`nv`, `sh`) after an expansion that
    starts it."""
    assert bash(command).returncode == 2, command


@pytest.mark.parametrize(
    "command",
    [
        "cat $x",
        "cat $base.$ext",
        "cat $d.txt",
        "cat x.e$y",
        "cat x.s$y",
        "cat .${y}",
        "cat $d.env",
        "cat .$$",
        "cat .e$y.txt",
        "cat .e${y}x",
        'cat .e"n"x.example',
        "cat ${x}sha1",
        "cat ${x}ssh1",
        "cat x${y}nv",
        "cat ${x}n",
        "cat ${x}v",
        "cat ${x}.nv",
        "cat /tmp/x$y",
        "cat .${a}${b}",
    ],
)
def test_a_name_not_cut_at_a_stem_by_an_expansion_keeps_its_verdict(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 0, command


@pytest.mark.parametrize("command", ["cat ${x}nvm", "cat ${dir}env", "cat .s$n", "cat .en$LANG"])
def test_a_harmless_name_cut_the_same_way_is_a_known_false_refusal(bash: Run, command: str) -> None:
    """The cost of reading a name cut by an expansion: these are refused though no secret is
    meant (task 7 lists them in known-gaps)."""
    assert bash(command).returncode == 2, command


# The final review of slice 3a, F4a: a drvfs short name (`ENV~1`) spelled across an expansion, with
# the tilde and at least two letters of the stem written out.
SPELLED_SHORT_NAMES = [
    "cat E${x}V~1",
    "cat EN$x~1",
    "cat S${x}H~1",
    "cat ${x}NV~1",
    "cat ${x}SH~1",
    "cat e${x}v~1",
    "cat E${x}V~1.LOC",
    "cat E${x}VIRO~2",
    "cat E${x}V~12",
    "cat E${x}V~123.LOC",
    'cat "E${x}V"~1',
    "cat ~/S${x}H~1/id_rsa",
    "cat /mnt/c/p/E${x}V~1",
    "cat $(cat E${y}V~1)",
]


@pytest.mark.parametrize("command", SPELLED_SHORT_NAMES)
def test_a_short_name_spelled_across_an_expansion_is_refused(bash: Run, command: str) -> None:
    assert bash(command).returncode == 2, command


@pytest.mark.parametrize(
    "command",
    [
        "cat $x~1",
        "cat ${x}~1",
        "cat E$x~1",
        "cat ${x}V~1",
        "cat E${x}",
        "cat ENV$x",
        "cat HEAD~1",
        "cat x$y~1",
        "cat X${x}V~1",
        "cat E${x}V~",
        "cat E${x}V~x",
        "cat $base~2",
        "git diff $base~1 -- readme",
        "cat E${x}VIROXXX~1",
        "cat E${x}V~1x/y~z",
    ],
)
def test_a_name_that_is_no_short_name_spelled_across_an_expansion_keeps_its_verdict(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 0, command


# F4b: a `)` inside a `$(...)` that is not its close: a case arm's, or one in a comment.
HIDDEN_BY_A_CLOSE_IN_THE_GROUP = [
    "cat .e$(case a in a)true;; esac)nv",
    "cat .e$(case a in (a) true;; esac)nv",
    "cat .e$(case a in b|a) true;; c) false;; esac)nv",
    "cat .e$(: #)x\n)nv",
    "cat .e$(echo a # )\n)nv",
    "cat .e$(case a in a) : #);;\n esac)nv",
    "cat .e$(case $(echo a) in a)true;; esac)nv",
    "cat .e$(case a in a) case b in b) true;; esac;; esac)nv",
    "cat .e$(case a in @(a|b))true;; esac)nv",
    "cat .$(case a in a)true;; esac)env",
    "cat ~/.s$(case a in a)true;; esac)sh/id_rsa",
]

# The reader cannot be sure where a group closes when a `case` sits inside a bracket of it (`$( (case
# a in a) :;; esac) 2>&1)`: the arm's `)` is read as a bracket's) or a `<<` is in it (the body of a
# heredoc is text, its `)` no close). Then the rest of the word is any text, as an expansion is, and
# the name cut off before it is refused (the re-review of the fix round).
HIDDEN_BY_AN_UNSURE_CLOSE = [
    "cat .e$( (case a in a) :;; esac)2>/dev/null)nv",
    "cat .e$( ( case a in a) :;; esac ) 2>/dev/null)nv",
    "cat .e$(: <<X\n)x\nX\n)nv",
    "cat .e$(: <<'X'\n)x\nX\n)nv",
    "cat .e$(: <<-X\n\t)x\nX\n)nv",
    "cat ~/.s$(: <<X\n)x\nX\n)sh/id_rsa",
    "cat .e$( (case a in a) :;; esac)'2>/dev/null)'nv",
    "cat .e$(: <<X\n)x\nX\n)\\nv",
    # The name after the group stays read as it was: no refusal of today is lost.
    "cat $( (case a in a) :;; esac)2>&1)/.env",
    "cat $(: <<X\n)x\nX\n)/.env",
    "cat $(: <<X\n)x\nX\n).env",
]


@pytest.mark.parametrize("command", HIDDEN_BY_AN_UNSURE_CLOSE)
def test_a_group_the_reader_is_unsure_of_makes_the_rest_of_the_word_an_expansion(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 2, command


@pytest.mark.parametrize(
    "command",
    [
        "cat $(cat <<X\na\nX\n)",
        "cat x.e$(: <<X\n)x\nX\n)nv",
        "echo $( (case a in a) :;; esac) ok",
        "echo $(cat <<X\n)x\nX\n) ok",
        "cat $((1<<2)).txt",
        "cat $(cat <<< x)",
        "cat $( (case a in a) :;; esac)",
    ],
)
def test_a_group_the_reader_is_unsure_of_that_hides_no_secret_keeps_its_verdict(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 0, command


@pytest.mark.parametrize("command", HIDDEN_BY_A_CLOSE_IN_THE_GROUP)
def test_a_group_is_closed_at_its_own_paren_not_at_a_case_arm_or_a_comment(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 2, command


@pytest.mark.parametrize(
    "command",
    [
        "echo $(case a in a) echo x;; esac) ok",
        "echo $(: #)\n) ok",
        "cat $(case a in a) echo x;; esac).txt",
        "cat x.e$(case a in a)true;; esac)nv",
        "cat .e$(case a in a)true;; esac)x",
        "echo $(echo a#b) ok",
    ],
)
def test_a_group_with_a_case_or_a_comment_that_hides_no_secret_keeps_its_verdict(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 0, command


def test_a_group_with_a_case_is_read_the_old_way_too() -> None:
    """The reader is not sure of its own read of a case or a comment, so the old reading (close at
    the first `)`) stays among the readings: a refusal of today is never lost."""
    text = "cat .e$(case a in a)true;; esac)nv"
    assert deny_secrets.other_readings(text)
    assert "cat .e\0true;; esac)nv" in deny_secrets.other_readings(text)


# F4c: the default of `${x:-WORD}`, `${x-WORD}`, `${x:=WORD}` and `${x=WORD}` may be the word.
DEFAULTS_THAT_ARE_NAMES = [
    "cat ${x:-.env}",
    "cat ${x-.env}",
    'cat "${x:-.env}"',
    "cat ${x:=.env}",
    "cat ${x=.env}",
    "cat ${x:+.env}",
    "cat ${x+.env}",
    "cat ${1:-.env}",
    "cat ${x[0]:-.env}",
    "cat ${x:-.env}.local",
    "cat ${x:-.e'n'v}",
    "cat ${x:-.e${y}nv}",
    "cat ${x:-${y:-.env}}",
    "cat ~/${x:-.ssh}/id_rsa",
    "cat ${x:-.e}${y:-nv}",
    "cat ${x:-.e}nv",
    "cat .e${x:-n}v",
    'echo "$(cat ${x:-.env})"',
]


@pytest.mark.parametrize("command", DEFAULTS_THAT_ARE_NAMES)
def test_the_default_of_a_parameter_expansion_is_read_as_part_of_the_word(
    bash: Run, command: str
) -> None:
    assert bash(command).returncode == 2, command


@pytest.mark.parametrize(
    "command",
    [
        "cat ${x:-foo}",
        "cat ${x-foo}",
        'cat "${x:-foo}"',
        "cat ${x:=foo}",
        "cat ${x:-foo}.txt",
        "cat ${x:-}",
        "cat ${x:-$y}",
        "cat ${x:-readme}.md",
        "cat ${x#.e}",
        "cat ${x:-a b}",
        "cat '${x:-.e}'",
    ],
)
def test_a_default_that_names_no_secret_keeps_its_verdict(bash: Run, command: str) -> None:
    proc = bash(command)
    assert proc.returncode == 0, proc.stderr


def test_a_name_in_the_text_is_still_read_beside_an_expansion(bash: Run) -> None:
    assert bash('cat "$x" .env').returncode == 2
    assert bash("cat $x/.ssh/id_rsa").returncode == 2
    assert bash("cat rows[0].env $x").returncode == 0


def search(call: Run, tool: str, glob: str, **more: object):
    key = "glob" if tool == "Grep" else "pattern"
    extra = {"pattern": "KEY"} if tool == "Grep" else {}
    return call(tool, **{key: glob}, **extra, **more)


@pytest.mark.parametrize("tool", ["Grep", "Glob"])
@pytest.mark.parametrize(
    "glob",
    [".{en,x}v", ".e{n,x}v", "~/.s{s,x}h/*", "{a,.env}", "dir/.{en,x}v", ".e{{n,m},x}v"],
)
def test_a_brace_glob_of_a_search_is_read_as_the_names_it_makes(
    call: Run, tool: str, glob: str
) -> None:
    proc = search(call, tool, glob)
    assert proc.returncode == 2, (tool, glob)
    assert "blocked" in proc.stderr


@pytest.mark.parametrize("tool", ["Grep", "Glob"])
def test_a_brace_glob_is_read_from_the_search_path_too(call: Run, tool: str) -> None:
    assert search(call, tool, "{x,.e{n,m}v}", path="/work").returncode == 2


@pytest.mark.parametrize("tool", ["Grep", "Glob"])
@pytest.mark.parametrize(
    "glob",
    [
        "**/*.{py,md}",
        "{src,tests}/**/*.py",
        "*.{ts,tsx}",
        "f{1..3}",
        "{a b,c}",
        "x{a,b}",
    ],
)
def test_a_brace_glob_with_no_secret_name_is_allowed(call: Run, tool: str, glob: str) -> None:
    proc = search(call, tool, glob)
    assert proc.returncode == 0, (tool, glob, proc.stderr)


@pytest.mark.parametrize("tool", ["Grep", "Glob"])
@pytest.mark.parametrize("glob", [".env.{example,sample}", "x{a,b}.env"])
def test_a_brace_glob_is_still_read_as_written(call: Run, tool: str, glob: str) -> None:
    """Its words are read in addition to the glob as written, so no verdict moves toward allow."""
    assert search(call, tool, glob).returncode == 2


# CPU time of the hook's whole run, interpreter start included, not wall-clock: a loaded CI runner
# stretches the wall time of a right run past a bound that a slow one would still miss. The hook
# neither sets a deadline of its own nor is run under one, so a slow run is not cut short. The
# right run (the cap of `shell_words.BRACE_MEMBERS` words refuses the braces before they are
# expanded) costs 0.08 to 0.12 s of CPU on a developer machine, nearly all of it the interpreter's
# start. What these cases exist to catch is an expansion past the cap: the real break, none at
# all, makes `{a,b}` * 30 a billion words and never ends, so the break measured by hand is the cap
# raised to 2**22 and 2**23 words: 0.8 s and 1.6 to 2.0 s (a cap doubled costs twice as much),
# 470 and 920 MB. The limit leaves the right run, mostly a start that a slow runner stretches, over
# 16 times its cost; it fails no cap at all, and a cap of 2**24 words or more (about 3.2 s).
BRACE_CPU_SECONDS = 2.0


@pytest.mark.parametrize("tool", ["Grep", "Glob"])
@pytest.mark.parametrize("glob", ["f{1..100}", "{a,b}" * 7, "{a,b}" * 30, "f{1..$N}", "{a,b}" * 65])
def test_a_brace_glob_that_cannot_be_expanded_is_blocked_naming_braces(
    call: Run, tool: str, glob: str
) -> None:
    with cpu_clock() as clock:
        proc = search(call, tool, glob)
    assert proc.returncode == 2
    assert "brace" in proc.stderr
    assert clock.seconds < BRACE_CPU_SECONDS


def test_thirty_braces_deep_in_a_command_is_blocked_at_once(bash: Run) -> None:
    with cpu_clock() as clock:
        proc = bash("cat " + "{a,b}" * 30)
    assert proc.returncode == 2
    assert "brace" in proc.stderr
    assert clock.seconds < BRACE_CPU_SECONDS


@pytest.mark.parametrize(
    "word",
    [
        '.e"n"v',
        ".e'n'v",
        '".e"nv',
        r".e\nv",
        '.e""nv',
        "'a b'c",
        r'"a\$b"',
        r'"a\\b"',
        r'"a\nb"',
        'd/.s"s"h',
        "'a'\"b\"c",
    ],
)
def test_the_reading_of_a_word_is_the_value_shell_words_reads(word: str) -> None:
    commands = shell_words.simple_commands("cat " + word)
    assert commands is not None, word
    value = commands[0].words[1].value
    assert value is not None, word
    assert deny_secrets.readings(word)[0] == value, word


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a${y}b", ["a{W}b", "y"]),
        ("a$y.b", ["a{W}.b"]),
        ('a"$y"b', ["a{W}b"]),
        ("a'$y'b", ["a$yb"]),
        ("a$(echo 'x)')b", ["a{W}b", "echo x)"]),
        ("a`b`c", ["a{W}c", "b"]),
        ("a${y:-'}'}b", ["a{W}b", "y:-}"]),
        ("a$(b $(c) (d))e", ["a{W}e", "c", "b {W} (d)"]),
        ("a$((1+2))b", ["a{W}b", "(1+2)"]),
        (r"a$'b\x41'c", ["abAc"]),
        (r"a$'\x2e\056\u002e\n'c", ["a...\nc"]),
        (r"a$'\q'c", [r"a\qc"]),
        ("a$'b'c", ["abc"]),
        ('a$"b"c', ["abc"]),
        ('"unterminated', ["unterminated"]),
        ("a$(unterminated", ["a{W}", "unterminated"]),
        ("a$", ["a$"]),
        ("a$ b", ["a$ b"]),
        ('"a\\"b', ['a"b']),
        ('"a\\$b"', ["a$b"]),
        ('"a\\nb"', ["a\\nb"]),
        ("a\\\nb", ["ab"]),
    ],
)
def test_an_expansion_reads_as_a_wildcard_and_its_inside_as_text(
    text: str, expected: list[str]
) -> None:
    wild = deny_secrets.WILD
    assert deny_secrets.readings(text) == [one.replace("{W}", wild) for one in expected]


# The added reads are linear: a line of 4n words takes about 4 times as long as one of n words (a
# quadratic read takes 16 times). The test asserts that growth, not a wall-clock bound, so that a
# loaded machine does not flake it; the best of a few runs drops a noisy one.
SMALL, LARGE = 5_000, 20_000
LINE_SHAPES = {
    "quotes": lambda n: "cat " + "\"a\"b'c' " * n,
    "splices": lambda n: "cat " + "x${y}z " * n,
    "one-word": lambda n: "cat " + "a${y}" * n,
    "glued-names": lambda n: "cat " + 'x.e"n"v ' * n,
    "glued-splices": lambda n: "cat " + "x.e${y}nv " * n,
    "substitutions": lambda n: "cat " + "$(echo a) " * n,
    "nested": lambda n: "cat " + "$(" * n + ")" * n,
    "backticks": lambda n: "cat " + "`a` " * n,
    "dots": lambda n: "cat " + "x.${y} " * n,
    "dot-splices": lambda n: "cat " + ".e${y}x " * n,
    "cut-runs": lambda n: "cat " + "x.e$y ${z}.t $w.$v " * n,
    "short-names": lambda n: "cat " + "E${x}V~1x " * n,
    "short-name-word": lambda n: "cat " + "e${x}" * n + "~1",
    "case-groups": lambda n: "cat " + "$(case a in a) :;; esac) " * n,
    "comments": lambda n: "cat " + "$(: # c\n) " * n,
    "one-case-group": lambda n: "cat $(" + "case a in a) :;; esac; " * n + ")",
    "unsure-case-groups": lambda n: "cat " + "$( (case a in a) :;; esac)xy " * n,
    "unsure-heredoc-groups": lambda n: "cat " + "$(: <<X\n)x\nX\n)nv " * n,
    "unsure-one-word": lambda n: "cat " + "$( (case a in a) :;; esac)'a b'" * n,
    "defaults": lambda n: "cat " + "${x:-a} " * n,
    "nested-defaults": lambda n: "cat " + "${x:-" * n + "a" + "}" * n,
}


def best_decision_time(line: str, runs: int = 3) -> float:
    payload = {"tool_name": "Bash", "tool_input": {"command": line}}
    return best_time(lambda: deny_secrets.blocked(payload), runs)


@pytest.mark.parametrize("shape", LINE_SHAPES)
def test_the_added_reads_are_linear_on_a_long_line(shape: str) -> None:
    small = best_decision_time(LINE_SHAPES[shape](SMALL))
    large = best_decision_time(LINE_SHAPES[shape](LARGE))
    assert large < 8 * small + 0.05, f"{shape}: {small:.2f} s for {SMALL} words, {large:.2f} s"


BASH = shutil.which("bash")
WORD_PIECES = [
    "a",
    "b",
    "x",
    ".",
    "-",
    "/",
    "=",
    "e",
    "n",
    "v",
    "s",
    "h",
    ":",
    "%",
    "_",
    "1",
    "@",
]
ANSI_PIECES = [
    r"\x2e",
    r"\056",
    r"\u002e",
    r"\x65",
    r"\n",
    r"\t",
    r"\\",
    r"\'",
    r"\x73",
    "ab",
    ".",
]
WORDS = 300


class Dice:
    """A seeded generator (a linear congruential one), so the words are the same on every run."""

    def __init__(self, seed: int) -> None:
        self.state = seed

    def below(self, limit: int) -> int:
        self.state = (self.state * 6364136223846793005 + 1442695040888963407) % 2**64
        return (self.state >> 33) % limit

    def choice[T](self, items: list[T]) -> T:
        return items[self.below(len(items))]

    def between(self, low: int, high: int) -> int:
        return low + self.below(high - low + 1)


def generated_word(chance: Dice) -> str:
    """One word that bash reads whole: quoted and unquoted runs, backslash pairs, `$'..'` strings.
    A backslash always has a character after it (a lone one at the very end would be a line
    continuation to bash, a harmless difference: the reader reads it as the end of the text)."""
    pieces = []
    for _ in range(chance.between(1, 6)):
        kind = chance.choice(["plain", "single", "double", "escape", "ansi"])
        chars = [chance.choice(WORD_PIECES) for _ in range(chance.between(0, 4))]
        if kind == "plain":
            pieces.append("".join(chars))
        elif kind == "single":
            pieces.append("'" + "".join(chars) + chance.choice(["", "\\", '"', "$x"]) + "'")
        elif kind == "double":
            escaped = chance.choice(["", "\\\\", '\\"', "\\$", "\\q", "'"])
            pieces.append('"' + "".join(chars) + escaped + '"')
        elif kind == "escape":
            pieces.append("\\" + chance.choice(WORD_PIECES + ['"', "'", " ", "\\"]))
        else:
            inside = "".join(chance.choice(ANSI_PIECES) for _ in range(chance.between(1, 4)))
            pieces.append("$'" + inside + "'")
    return "".join(pieces)


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_the_reading_of_generated_words_is_what_bash_makes_of_them(tmp_path: Path) -> None:
    chance = Dice(20261205)
    words = [generated_word(chance) for _ in range(WORDS)]
    script = "".join(f"printf '%s\\0' {word}\n" for word in words)
    scratch = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "LC_ALL": "C.UTF-8"}
    proc = reaping.run_reaped(
        [str(BASH), "--noprofile", "--norc", "-c", script], timeout=30.0, cwd=tmp_path, env=scratch
    )
    assert proc.returncode == 0, proc.stderr
    values = proc.stdout.split("\0")[:-1]
    assert len(values) == WORDS
    wrong = [
        f"{word!r}: bash {value!r}, read {deny_secrets.readings(word)[0]!r}"
        for word, value in zip(words, values, strict=True)
        if deny_secrets.readings(word)[0] != value
    ]
    assert not wrong, "\n".join(wrong[:10])


# -- the files that hold a login: Claude Code's `.credentials.json` and Codex's `auth.json` ---------


@pytest.fixture(autouse=True)
def no_codex_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default Codex home, `~/.codex`: a CODEX_HOME of the machine's user is not read."""
    monkeypatch.delenv("CODEX_HOME", raising=False)


@pytest.fixture
def codex_work(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Codex home of another name, which CODEX_HOME gives."""
    folder = home / "codex-work"
    folder.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(folder))
    return folder


@pytest.fixture
def made(home: Path, run: Run) -> Run:
    """`made(tool, cwd="<home>/proj", **tool_input)`: one call made in `cwd`, with `<home>` in a
    string standing for the scratch home."""

    def call(
        tool: str, cwd: str = "<home>/proj", **tool_input: str
    ) -> subprocess.CompletedProcess[str]:
        here = str(home)
        filled = {key: value.replace("<home>", here) for key, value in tool_input.items()}
        return run({"tool_name": tool, "tool_input": filled, "cwd": cwd.replace("<home>", here)})

    return call


def assert_login_refused(proc: subprocess.CompletedProcess[str], name: str) -> None:
    said = f"coven deny-secrets: access to '{name}' is blocked (secrets)"
    assert (proc.returncode, proc.stderr.strip()) == (2, said)


def assert_passes(proc: subprocess.CompletedProcess[str]) -> None:
    assert (proc.returncode, proc.stderr) == (0, "")


@pytest.mark.parametrize(
    ("tool", "tool_input", "name"),
    [
        ("Read", {"file_path": "<home>/.claude/.credentials.json"}, ".credentials.json"),
        ("Read", {"file_path": "<home>/.codex/auth.json"}, "auth.json"),
        ("Read", {"file_path": "~/.codex/auth.json"}, "auth.json"),
        ("Read", {"file_path": "/proj/.codex/auth.json"}, "auth.json"),
        ("Grep", {"pattern": "token", "path": "<home>/.codex/auth.json"}, "auth.json"),
        ("Grep", {"pattern": "t", "path": "<home>/.codex", "glob": "auth.json"}, "auth.json"),
        ("Grep", {"pattern": "t", "path": "~/.codex", "glob": "{auth,x}.json"}, "auth.json"),
        ("Glob", {"pattern": "auth.json", "path": "~/.codex"}, "auth.json"),
        ("Glob", {"pattern": "**/auth.json", "path": "~/.codex"}, "auth.json"),
        ("Glob", {"pattern": "**/.credentials.json"}, ".credentials.json"),
        ("Read", {"file_path": "auth.json", "cwd": "<home>/.codex"}, "auth.json"),
        ("Grep", {"pattern": "t", "glob": "auth.json", "cwd": "<home>/.codex"}, "auth.json"),
    ],
)
def test_a_login_file_is_not_read_by_its_path(
    made: Run, tool: str, tool_input: dict[str, str], name: str
) -> None:
    assert_login_refused(made(tool, **tool_input), name)


@pytest.mark.parametrize(
    ("link", "target", "read"),
    [
        ("notes.txt", "codex-work/auth.json", "notes.txt"),
        ("shortcut", "codex-work", "shortcut/auth.json"),
        ("notes.txt", ".codex/auth.json", "notes.txt"),
        ("notes.txt", ".claude/.credentials.json", "notes.txt"),
    ],
)
@pytest.mark.usefixtures("codex_work")
def test_a_link_to_a_login_file_is_not_read(
    made: Run, home: Path, link: str, target: str, read: str
) -> None:
    (home / link).symlink_to(home / target)
    name = Path(read if link == "shortcut" else target).name
    assert_login_refused(made("Read", file_path=f"<home>/{read}"), name)


@pytest.mark.usefixtures("codex_work")
def test_a_codex_home_of_another_name_is_guarded_by_path(made: Run) -> None:
    assert_login_refused(made("Read", file_path="<home>/codex-work/auth.json"), "auth.json")
    assert_passes(made("Read", file_path="<home>/codex-work/config.toml"))


def test_a_codex_home_that_is_a_link_is_guarded_where_it_leads(made: Run, home: Path) -> None:
    (home / "data").mkdir()
    (home / ".codex").symlink_to(home / "data")
    assert_login_refused(made("Read", file_path="<home>/data/auth.json"), "auth.json")
    assert_login_refused(made("Bash", command="cat <home>/data/auth.json"), "auth.json")


@pytest.mark.parametrize(
    "command",
    [
        "cat ~/.codex/auth.json",
        "cat $HOME/.codex/auth.json",
        'cat "$CODEX_HOME"/auth.json',
        "cat ${CODEX_HOME:-~/.codex}/auth.json",
        "cat ${CODEX_HOME:-/opt/cx}/auth.json",
        "CODEX_HOME=/opt/cx cat /opt/cx/auth.json",
        "cd ~/.codex && cat auth.json",
        "cd ~/.codex && cat {auth,x}.json",
        "cd ~/.c{o,x}dex && cat auth.json",
        'cd ~/.co"dex" && cat auth.json',
        'cat ~/.codex/au"th".json',
        "cat ~/.codex/${x:-auth.json}",
        "cp ~/.codex/{auth,config}.json /tmp",
        "cat .codex/auth.json",
    ],
)
def test_a_command_does_not_read_codexs_login(made: Run, command: str) -> None:
    assert_login_refused(made("Bash", command=command), "auth.json")


@pytest.mark.parametrize(
    "command",
    [
        "cat ~/.claude/.credentials.json",
        "python3 -c \"open('/x/.claude/.credentials.json')\"",
        'cat ~/.claude/.cred"ential"s.json',
        "cp ~/.claude/{.credentials,settings}.json /tmp",
        "cat .credentials.json",
    ],
)
def test_a_command_does_not_read_claude_codes_login(made: Run, command: str) -> None:
    assert_login_refused(made("Bash", command=command), ".credentials.json")


@pytest.mark.parametrize(
    ("cwd", "tool_input"),
    [
        ("<home>/.codex", {"command": "cat auth.json"}),
        ("<home>/.codex/sessions", {"command": "cat ../auth.json"}),
        ("<home>/shortcut", {"command": "cat auth.json"}),
        ("<home>/proj", {"command": "cat auth.json", "workdir": "<home>/.codex"}),
    ],
)
def test_a_command_run_in_the_codex_home_does_not_read_its_login(
    made: Run, home: Path, cwd: str, tool_input: dict[str, str]
) -> None:
    (home / ".codex").mkdir()
    (home / "shortcut").symlink_to(home / ".codex")
    assert_login_refused(made("Bash", cwd=cwd, **tool_input), "auth.json")


@pytest.mark.parametrize(
    ("cwd", "command"),
    [
        ("<home>/proj", "cat <home>/codex-work/auth.json"),
        ("<home>/proj", "cat ~/codex-work/auth.json"),
        ("<home>/proj", 'cat "$HOME/codex-work/auth.json"'),
        ("<home>/proj", "cat ${HOME}/codex-work/auth.json"),
        ("<home>/proj", "cd ~/codex-work && cat auth.json"),
        ("<home>", "cat codex-work/auth.json"),
        ("<home>", "cd codex-work && cat auth.json"),
        ("<home>/proj", "cat ~//codex-work/auth.json"),
        ("<home>/codex-work", "cat auth.json"),
        ("<home>/proj", "cat ~/.codex/auth.json"),
    ],
)
@pytest.mark.usefixtures("codex_work")
def test_a_codex_home_of_another_name_is_guarded_in_a_command(
    made: Run, cwd: str, command: str
) -> None:
    assert_login_refused(made("Bash", cwd=cwd, command=command), "auth.json")


def test_a_codex_home_with_a_blank_in_its_path_is_found_in_a_command(
    made: Run, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODEX_HOME", str(home / "My Codex"))
    assert_login_refused(made("Bash", command='cat "<home>/My Codex/auth.json"'), "auth.json")


@pytest.mark.parametrize(
    "command",
    [
        "cat auth.json",
        "cat src/auth.json",
        "cat ~/.local/share/x/auth.json",
        "cat my.codex/auth.json",
        "cat ~/.codex-old/auth.json",
        "cat .codexrc auth.json",
        "cat ~/.codex/auth.json.md",
        "cat ~/.codex/oauth.json",
        "rg -n 'auth.json' docs",
        "git commit -m 'never read ~/.codex/auth.json'",
        "cat ~/.codex/config.toml",
        "ls ~/.codex",
        "cat my.credentials.json",
        "cat .credentials.json.md",
    ],
)
def test_a_command_may_name_other_files(made: Run, command: str) -> None:
    assert_passes(made("Bash", command=command))


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "/proj/auth.json"}),
        ("Read", {"file_path": "/proj/src/auth.json"}),
        ("Read", {"file_path": "auth.json"}),
        ("Read", {"file_path": "/proj/my.codex/auth.json"}),
        ("Read", {"file_path": "<home>/.codex/worktrees/p/auth.json"}),
        ("Read", {"file_path": "/proj/my.credentials.json"}),
        ("Grep", {"pattern": "auth.json", "path": "<home>/.codex"}),
        ("Write", {"file_path": "tests/fixtures/.credentials.json", "content": "{}"}),
        ("Write", {"file_path": "/proj/auth.json", "content": "{}"}),
        ("Edit", {"file_path": "<home>/.codex/auth.json", "new_string": "{}"}),
    ],
)
def test_another_auth_json_and_a_write_stay_allowed(
    made: Run, tool: str, tool_input: dict[str, str]
) -> None:
    assert_passes(made(tool, **tool_input))


@pytest.mark.parametrize("configured", ["", "loop", "codex-work"])
def test_an_odd_codex_home_neither_crashes_nor_opens_the_login(
    made: Run, home: Path, monkeypatch: pytest.MonkeyPatch, configured: str
) -> None:
    (home / "loop").symlink_to(home / "loop")
    monkeypatch.setenv("CODEX_HOME", str(home / configured) if configured else "")
    assert_passes(made("Bash", command="cat auth.json"))
    assert_passes(made("Read", file_path="<home>/proj/auth.json"))
    assert_login_refused(made("Bash", command="cat ~/.codex/auth.json"), "auth.json")
    assert_login_refused(made("Read", file_path="<home>/.codex/auth.json"), "auth.json")


@pytest.mark.parametrize("cwd", [None, 5, "relative", "/nowhere/\0", "/nowhere/gone"])
def test_an_odd_cwd_neither_crashes_nor_opens_the_login(run: Run, cwd: object) -> None:
    for tool, tool_input in (
        ("Bash", {"command": "cat .codex/auth.json"}),
        ("Read", {"file_path": ".codex/auth.json"}),
    ):
        proc = run({"tool_name": tool, "tool_input": tool_input, "cwd": cwd})
        assert_login_refused(proc, "auth.json")
    assert_passes(run({"tool_name": "Bash", "tool_input": {"command": "cat a.json"}, "cwd": cwd}))


# -- a path judged where the kernel opens it ----------------------------------------------------------


@pytest.fixture
def spelled(home: Path) -> dict[str, str]:
    """Each way to name the current folder, by its name in SPELLINGS."""
    (home / "spellings").mkdir()
    return spellings(home / "spellings")


@pytest.mark.parametrize("tool", ["Write", "Edit", "NotebookEdit"])
@pytest.mark.parametrize("name", SPELLINGS)
def test_a_write_by_a_process_link_is_blocked(project, write, spelled, tool, name):
    proc = write(tool, writer_input(tool, f"{spelled[name]}/notes.md", "x"), project)
    assert proc.returncode == 2, spelled[name]
    assert "is blocked (proc: " in proc.stderr


@pytest.mark.parametrize(
    "target",
    [
        "/dev/fd/../status",
        "/dev/fd/../root/tmp/x",
        "/dev/fd/9",
        "/dev/fd/9/x",
        "to-proc/sys/x",
        "to-proc/../proc/self/comm",
        "to-fd/../cwd/routes/[id].tsx",
        "to-fd/../cwd/$id.tsx",
        "  to-fd/../cwd/notes.md ",
    ],
)
def test_a_write_that_ends_in_proc_or_goes_by_a_process_is_blocked(project, run_hook, target):
    """A real process: which descriptors are open decides what the hook finds, and pytest has more."""
    link(project / "to-proc", "/proc")
    link(project / "to-fd", "/dev/fd")
    tool_input = writer_input("Write", target, "x")
    payload = {"tool_name": "Write", "tool_input": tool_input, "cwd": str(project)}
    proc = run_hook(SCRIPT, payload, cwd=project.parent.parent)
    assert proc.returncode == 2, target
    assert "is blocked (proc: " in proc.stderr


def test_a_write_beside_the_folder_a_link_leads_to_is_judged_there(home, project, write):
    (home / ".ssh" / "keys").mkdir(parents=True)
    link(project / "lk", home / ".ssh" / "keys")
    proc = write("Write", writer_input("Write", "lk/../config", "x"), project)
    assert proc.returncode == 2
    assert f"(secrets: it leads to a guarded place, {home}/.ssh/config)" in proc.stderr


@pytest.mark.parametrize("tool", WRITERS)
@pytest.mark.parametrize(
    "target",
    [
        "docs/a.md",
        "docs/new/folder/a.md",
        "docs/../a.md",
        "sub/../new/a.md",
        "to-file.md",
        "//tmp/a.md",
        "/dev/null",
        "/dev/shm/a.md",
        "~/a.md",
        "routes/[id].tsx",
        "routes/$id/page.tsx",
        "$other/a.md",
        "[to]*/a.md",
        ".env.example",
    ],
)
def test_a_write_by_no_process_link_passes(project, write, tool, target):
    """The links to a process's own folder beside the target are not what its name says: a write
    tool reads a name, not a pattern."""
    link(project / "docs", "sub")
    link(project / "to-file.md", "sub/a.md")
    link(project / "to-cwd", "/proc/self/cwd")
    link(project / "t", "/proc/self/cwd")
    proc = write(tool, writer_input(tool, target), project)
    assert (proc.returncode, proc.stderr) == (0, ""), target


@pytest.mark.usefixtures("codex_work")
@pytest.mark.parametrize("name", SPELLINGS)
def test_a_login_is_not_read_through_a_name_of_the_codex_home(
    made: Run, spelled: dict[str, str], name: str
) -> None:
    here, path = "<home>/codex-work", spelled[name]
    assert_login_refused(made("Read", here, file_path=f"{path}/auth.json"), "auth.json")
    assert_login_refused(made("Bash", here, command=f"cat {path}/auth.json"), "auth.json")
    assert_passes(made("Read", here, file_path=f"{path}/config.toml"))
    assert_passes(made("Bash", here, command=f"cat {path}/config.toml"))


@pytest.fixture
def linked_home(home: Path, codex_work: Path) -> None:
    """Links in the project into folders of the Codex home, one of them by a link of its own."""
    (home / "proj").mkdir()
    (codex_work / "sessions" / "day").mkdir(parents=True)
    (codex_work / "[x]").mkdir()
    (home / "proj" / "lk").symlink_to(codex_work)
    (home / "proj" / "logs").symlink_to(codex_work / "sessions")
    (home / "proj" / "$HOME").symlink_to(codex_work / "sessions")
    (home / "proj" / "src").mkdir()


THROUGH_A_LINK = [
    "lk/sessions/../auth.json",
    "logs/../auth.json",
    "./logs/day/../../auth.json",
    "<home>/proj/logs/../auth.json",
    "~/proj/logs/../auth.json",
    "/proc/self/root<home>/proj/logs/../auth.json",
    "/dev/fd/../cwd/logs/../auth.json",
]


@pytest.mark.usefixtures("linked_home")
@pytest.mark.parametrize("path", THROUGH_A_LINK)
def test_a_login_is_not_read_beside_the_folder_a_link_leads_to(made: Run, path: str) -> None:
    folder = path.removesuffix("/auth.json")
    for proc in (
        made("Read", file_path=path),
        made("Read", file_path=f" {path} "),
        made("Grep", pattern="t", path=path),
        made("Grep", pattern="t", path=folder, glob="auth.json"),
        made("Glob", pattern="{auth,x}.json", path=folder),
        made("Bash", command=f"cat {path}"),
        made("Bash", command=f"cat {folder}/au'th'.json"),
        made("Bash", command=f"cat {folder}/{{auth,x}}.json"),
    ):
        assert_login_refused(proc, "auth.json")


@pytest.mark.usefixtures("linked_home")
@pytest.mark.parametrize("path", ["$HOME/../auth.json", "lk/[x]/../auth.json"])
def test_a_name_with_a_pattern_character_is_walked_as_a_name(made: Run, path: str) -> None:
    assert_login_refused(made("Read", file_path=f"./{path}"), "auth.json")


@pytest.mark.usefixtures("linked_home")
def test_a_command_run_beside_the_folder_a_link_leads_to_does_not_read_the_login(
    made: Run,
) -> None:
    done = made("Bash", command="cat auth.json", workdir="<home>/proj/logs/..")
    assert_login_refused(done, "auth.json")


@pytest.mark.parametrize("path", ["/dev/fd/9/auth.json", "/proc/self/fd/9/auth.json"])
def test_a_login_name_in_a_folder_that_cannot_be_told_is_not_read(made: Run, path: str) -> None:
    assert_login_refused(made("Read", file_path=path), "auth.json")
    assert_login_refused(made("Bash", command=f"cat {path}"), "auth.json")


def test_a_codex_home_is_guarded_where_its_variable_leads(
    made: Run, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (home / "data" / "deep").mkdir(parents=True)
    (home / "lk").symlink_to(home / "data" / "deep")
    monkeypatch.setenv("CODEX_HOME", str(home / "lk/../cx"))
    assert_login_refused(made("Read", file_path="<home>/data/cx/auth.json"), "auth.json")
    assert_login_refused(made("Bash", command="cat ~/data/cx/auth.json"), "auth.json")
    assert_passes(made("Read", file_path="<home>/data/auth.json"))


@pytest.mark.usefixtures("linked_home")
@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Read", {"file_path": "src/../auth.json"}),
        ("Read", {"file_path": "/proc/self/cwd/auth.json"}),
        ("Read", {"file_path": "/proc/self/cwd/src/a.py"}),
        ("Read", {"file_path": "/proc/cpuinfo"}),
        ("Read", {"file_path": "/proc/self/status"}),
        ("Read", {"file_path": "/dev/null"}),
        ("Read", {"file_path": "/dev/stdin"}),
        ("Read", {"file_path": "lk/config.toml"}),
        ("Read", {"file_path": "logs/../config.toml"}),
        ("Read", {"file_path": "new/folder/auth.json"}),
        ("Read", {"file_path": "$other/auth.json"}),
        ("Glob", {"pattern": "**/*.py"}),
        ("Glob", {"pattern": "*/auth.json"}),
        ("Grep", {"pattern": "auth.json", "path": "src/.."}),
        ("Bash", {"command": "cat src/../auth.json"}),
        ("Bash", {"command": "cat /proc/self/cwd/auth.json"}),
        ("Bash", {"command": "cat $dir/auth.json"}),
        ("Bash", {"command": "cat /proc/cpuinfo auth.json > /dev/null"}),
        ("Bash", {"command": "rg '.*/auth.json' src | head -5"}),
        ("Bash", {"command": "ls logs/.."}),
    ],
)
def test_a_path_that_leads_to_no_login_keeps_its_answer(
    made: Run, tool: str, tool_input: dict[str, str]
) -> None:
    assert_passes(made(tool, **tool_input))


@pytest.mark.usefixtures("linked_home")
def test_without_the_path_walk_a_call_that_needs_it_is_blocked(
    run_hook: Run, home: Path, tmp_path: Path
) -> None:
    lone = tmp_path / "lone"
    shutil.copytree(HOOKS, lone, ignore=shutil.ignore_patterns("__pycache__"))
    (lone / "path_walk.py").unlink()

    def answer(tool: str, **tool_input: str) -> subprocess.CompletedProcess[str]:
        payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(home / "proj")}
        return run_hook(lone / SCRIPT.name, payload)

    for needs in (
        answer("Write", file_path="lk/a.md"),
        answer("Read", file_path="logs/../a.md"),
        answer("Bash", command="cat logs/../auth.json"),
    ):
        assert needs.returncode == 2
        assert "internal error" in needs.stderr
    assert_passes(answer("Read", file_path="src/a.md"))
    assert_passes(answer("Write", file_path="src/a.md"))
    assert_passes(answer("Bash", command="cat logs/../a.md"))


# -- a secret file read through a link ----------------------------------------------------------------


@pytest.fixture
def linked_secrets(home: Path, tmp_path: Path) -> None:
    """Links in the project, with harmless names, to guarded files and to ordinary ones."""
    project = home / "proj"
    real = tmp_path / "real"
    for folder in (project / "src", home / ".ssh" / "day", real / "sub", real / "ENV~1"):
        folder.mkdir(parents=True)
    (real / ".envrc.d").mkdir()
    for name in (".env", ".env.local", ".env.example", ".ENV", "environment", "a.py"):
        (real / name).write_text("x", encoding="utf-8")
    link(project / "keys", home / ".ssh")
    link(project / "keys-again", "keys")
    link(project / "day", home / ".ssh" / "day")
    link(project / "pub", home / ".ssh" / "id_rsa.pub")
    link(project / "settings", real / ".env")
    link(project / "settings-again", "settings")
    link(project / "local", real / ".env.local")
    link(project / "upper", real / ".ENV")
    link(project / "gone", real / "none" / ".env")
    link(project / "[id]", home / ".ssh")
    link(project / "sample", real / ".env.example")
    link(project / "other", real)
    link(project / "short", real / "ENV~1")
    link(project / "hooks", real / ".envrc.d")
    link(project / "plain", real / "environment")


@pytest.mark.usefixtures("linked_secrets")
@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("keys/id_rsa", ".ssh"),
        ("keys", ".ssh"),
        ("keys-again/new/id_rsa", ".ssh"),
        ("day/../id_rsa", ".ssh"),
        ("pub", ".ssh"),
        ("[id]/id_rsa", ".ssh"),
        ("<home>/proj/keys/id_rsa", ".ssh"),
        ("~/proj/keys/id_rsa", ".ssh"),
        ("/proc/self/cwd/keys/id_rsa", ".ssh"),
        ("settings", ".env"),
        ("settings-again", ".env"),
        ("src/../settings", ".env"),
        ("local", ".env.local"),
        ("upper", ".ENV"),
        ("gone", ".env"),
    ],
)
def test_a_secret_is_not_read_through_a_link(made: Run, path: str, name: str) -> None:
    for proc in (
        made("Read", file_path=path),
        made("Read", file_path=f" {path} "),
        made("Grep", pattern="t", path=path),
        made("Glob", pattern=path),
    ):
        assert_login_refused(proc, name)


@pytest.mark.usefixtures("linked_secrets")
def test_a_secret_is_not_read_beside_a_folder_or_from_a_linked_one(made: Run) -> None:
    # Pins: a path that is walked is matched in any case, and the call's own folder is walked too.
    assert_login_refused(made("Read", file_path="src/../.ENV"), ".ENV")
    assert_login_refused(made("Read", "<home>/proj/keys", file_path="id_rsa"), ".ssh")


@pytest.mark.usefixtures("linked_secrets")
@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Glob", {"pattern": "*", "path": "keys"}),
        ("Glob", {"pattern": "keys/**/*"}),
        ("Glob", {"pattern": "{src,keys}/id_rsa"}),
        ("Grep", {"pattern": "t", "path": "src", "glob": "../keys/*"}),
    ],
)
def test_a_search_does_not_enter_the_ssh_folder_through_a_link(
    made: Run, tool: str, tool_input: dict[str, str]
) -> None:
    assert_login_refused(made(tool, **tool_input), ".ssh")


@pytest.mark.usefixtures("linked_secrets")
@pytest.mark.parametrize(
    "path",
    [
        "sample",
        "other",
        "other/a.py",
        "other/sub/../a.py",
        "short",
        "short/a.py",
        "hooks",
        "hooks/a.sh",
        "plain",
        "other/environment",
        "missing.txt",
        "no/such/folder/a.py",
        "src/a.py",
        "/proc/cpuinfo",
    ],
)
def test_a_link_to_no_secret_is_read(made: Run, path: str) -> None:
    for proc in (
        made("Read", file_path=path),
        made("Grep", pattern="t", path=path),
        made("Glob", pattern=path),
        made("Glob", pattern="*.py", path=path),
    ):
        assert_passes(proc)


@pytest.mark.usefixtures("linked_secrets")
def test_a_template_in_a_linked_folder_is_read(made: Run) -> None:
    assert_passes(made("Read", file_path="other/.env.example"))


def test_an_env_file_behind_a_link_and_a_short_name_is_not_read(
    made: Run, home: Path, tmp_path: Path
) -> None:
    (home / "proj").mkdir()
    link(home / "proj" / "settings", tmp_path / "ENV~1" / ".env")
    assert_login_refused(made("Read", file_path="settings"), ".env")
