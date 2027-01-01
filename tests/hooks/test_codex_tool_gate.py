"""The Codex tool gate: the secrets check and the production guard on a tool call as Codex describes
it. Every system, host and tool here is invented, and a command is only a string the gate reads."""

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from isolation import require_scratch_home
from path_spellings import SPELLINGS, spellings
from support import load_module

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
SCRIPT = HOOKS / "codex_tool_gate.py"
ROLE = "COVEN_SESSION_ROLE"
THREAD = "0199c000-0000-7000-8000-000000000001"
TARGET_COMMAND = "psql -h db.example.internal -c 'select 1'"
TARGET_TOOL = "mcp__prod-db__run-query"
TOOLS = [TARGET_TOOL, "mcp__a.b__t", "mcp__x-y__read", "mcp__x.y__read"]
SECRET = ".env"
SECRETS = "coven deny-secrets: "
NEEDS_APPROVAL = "coven prod-guard: 'orders-db' is production"
UNCHECKED = "coven: could not check this call ("
RESTRICTED = "coven prod-guard: a 'pm' session cannot write to "
HASH = "_0123456789ab"

type Run = Callable[..., subprocess.CompletedProcess[str]]
type Payload = dict[str, object]

gate = load_module(SCRIPT, "coven_codex_tool_gate")


# -- a store, a project and the payloads Codex sends ------------------------------------------------


def commit(store: Path) -> None:
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "test"]):
        subprocess.run(["git", "-C", str(store), *args], check=True, capture_output=True)


@pytest.fixture
def home() -> Path:
    return require_scratch_home()


@pytest.fixture
def store(home: Path) -> Path:
    """The default store with a committed guard.json; that file alone switches the guard on."""
    store = home / "coven-memory"
    for folder in ("systems", "approvals", "user"):
        (store / folder).mkdir(parents=True)
    target = {
        "system": "orders-db",
        "kind": "production",
        "match": [r"db\.example\.internal"],
        "tools": TOOLS,
    }
    (store / "systems/guard.json").write_text(json.dumps({"targets": [target]}))
    commit(store)
    return store


@pytest.fixture
def work(home: Path) -> Path:
    work = home / "proj"
    work.mkdir()
    return work


@pytest.fixture(autouse=True)
def codex_home(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The default Codex home, which no variable names."""
    monkeypatch.delenv("CODEX_HOME", raising=False)
    folder = home / ".codex"
    folder.mkdir()
    return folder


@pytest.fixture(autouse=True)
def plain_record(home: Path) -> None:
    """The session of these calls is on record as plain: only a role in the environment restricts
    it. test_codex_session.py has the records."""
    file = home / ".config/coven/codex-threads" / THREAD
    file.parent.mkdir(parents=True)
    file.write_text('{"schema": 1, "role": null}')


def call(tool: str, cwd: Path, **tool_input: object) -> Payload:
    """What Codex CLI 0.179.0 was seen to send before a tool call."""
    return {
        "session_id": THREAD,
        "transcript_path": "/scratch/codex/sessions/rollout.jsonl",
        "cwd": str(cwd),
        "hook_event_name": "PreToolUse",
        "permission_mode": "default",
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_use_id": "call_1",
    }


def patch_of(*headers: str) -> str:
    changes = "".join(f"{header}\n+x\n" for header in headers)
    return f"*** Begin Patch\n{changes}*** End Patch\n"


def add_file(name: str) -> str:
    return patch_of(f"*** Add File: {name}")


# Commands of a session with a role that write the Codex home through a program.
PROGRAMS_THAT_WRITE_THE_CODEX_HOME = [
    "python3 -c \"import pathlib; (pathlib.Path.home()/'.codex'/'config.toml').write_text('x')\"",
    "python3 -c \"import os; open(os.path.expanduser('~')+'/.codex/config.toml','w').write('x')\"",
    "node -e \"require('fs').writeFileSync(require('os').homedir()+'/.codex/config.toml','x')\"",
    "python3 - <<'EOF'\nimport pathlib\n"
    "(pathlib.Path.home() / '.codex' / 'hooks.json').write_text('{}')\nEOF",
]


def shell_patch(name: str) -> str:
    return f"true; apply_patch <<'EOF'\n{add_file(name)}EOF"


@pytest.fixture
def judge(run_hook: Run, work: Path) -> Run:
    """`judge(tool, role=None, env=None, **tool_input)`: the gate on one call made in `work`."""

    def judge(
        tool: str, role: str | None = None, env: dict[str, str] | None = None, **tool_input: object
    ) -> subprocess.CompletedProcess[str]:
        roles = {} if role is None else {ROLE: role}
        return run_hook(SCRIPT, call(tool, work, **tool_input), {**roles, **(env or {})}, cwd=work)

    return judge


def assert_allowed(done: subprocess.CompletedProcess[str]) -> None:
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")


def assert_refused(done: subprocess.CompletedProcess[str], reason: str) -> None:
    assert done.returncode == 2, done.stderr
    assert reason in done.stderr
    assert done.stdout == ""


def approve(store: Path, *, commands: list[str], tools: list[str], hours: float = 1) -> None:
    record = {
        "id": "a",
        "system": "orders-db",
        "commands": commands,
        "tools": tools,
        "expires": (datetime.now(UTC) + timedelta(hours=hours)).isoformat(),
    }
    (store / "approvals/a.json").write_text(json.dumps(record))
    commit(store)


# -- the paths of a patch ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "paths"),
    [
        (add_file("a.py"), ["a.py"]),
        (patch_of("*** Update File: a.py", "*** Move to: b.py"), ["a.py", "b.py"]),
        (patch_of("*** Add File: a.py", "*** Delete File: b.py"), ["a.py", "b.py"]),
        (add_file("a.py").replace("\n", "\r\n"), ["a.py"]),
        (f"<<'EOF'\n{add_file('a.py')}EOF", ["a.py"]),
        (patch_of("\v*** Add File: a.py"), ["a.py"]),
        (patch_of("\f*** Add File: a.py"), ["a.py"]),
        (patch_of("\u0085*** Add File: a.py"), ["a.py"]),
        (patch_of("\u00a0*** Add File: a.py"), ["a.py"]),
        (patch_of("\u2028*** Add File: a.py"), ["a.py"]),
        (add_file("a\u0085b.py"), ["a\u0085b.py"]),
        (add_file("a\u00a0b.py"), ["a\u00a0b.py"]),
        (add_file("a\u2028b.py"), ["a\u2028b.py"]),
        (add_file(" a.py"), [" a.py"]),
        (add_file("a.py").replace("+x", "+*** Add File: b.py"), ["a.py"]),
    ],
)
def test_patch_paths_reads_the_names_codex_reads(text: str, paths: list[str]) -> None:
    assert gate.patch_paths(text) == paths


@pytest.mark.parametrize(
    "text",
    [
        add_file("a\rb.py"),
        add_file("a\tb.py"),
        add_file("a\x1cb.py"),
        add_file("a.py\x1c"),
        add_file("a.py\x7f"),
        patch_of("\x1c*** Add File: a.py"),
        patch_of(),
        "",
    ],
)
def test_patch_paths_refuses_what_it_cannot_read_as_codex_does(text: str) -> None:
    with pytest.raises(gate.UnreadableCallError):
        gate.patch_paths(text)


def test_written_takes_tilde_and_variables_as_names_and_collapses_dots_as_text(
    tmp_path: Path,
) -> None:
    cwd = str(tmp_path)
    assert gate.written("~/a", cwd) == (f"{cwd}/~/a",)
    assert gate.written("$HOME/../a", cwd) == (f"{cwd}/a", f"{cwd}/$HOME/../a")
    assert gate.written("/x/../a", cwd) == ("/a", "/x/../a")


def test_written_adds_the_path_as_given_and_where_the_kernel_opens_it(tmp_path: Path) -> None:
    (tmp_path / "deep/er").mkdir(parents=True)
    (tmp_path / "work").mkdir()
    (tmp_path / "work/link").symlink_to(tmp_path / "deep/er")
    cwd = str(tmp_path / "work")

    beside = (f"{cwd}/a", f"{cwd}/link/../a", f"{tmp_path}/deep/a")
    assert gate.written("link/../a", cwd) == beside
    assert gate.written("/dev/fd/../cwd/a", cwd) == (
        "/dev/cwd/a",
        "/dev/fd/../cwd/a",
        f"{cwd}/a",
    )


def test_written_reads_no_component_as_a_pattern(tmp_path: Path) -> None:
    (tmp_path / "id").symlink_to("/proc/self/cwd")
    (tmp_path / "i").symlink_to(tmp_path / "elsewhere")
    cwd = str(tmp_path)
    for name in ("[id]/a.tsx", "$id/a.tsx", "*/a.tsx"):
        assert gate.written(name, cwd) == (f"{cwd}/{name}",)


def test_written_refuses_a_path_too_long_to_follow(tmp_path: Path) -> None:
    with pytest.raises(gate.UnreadableCallError):
        gate.written("a/" * 40_000 + "b", str(tmp_path))


def test_written_adds_where_a_link_leads(tmp_path: Path) -> None:
    (tmp_path / "target").mkdir()
    (tmp_path / "$HOME").symlink_to(tmp_path / "target")
    assert gate.written("$HOME/a", str(tmp_path)) == (
        f"{tmp_path}/$HOME/a",
        f"{tmp_path}/target/a",
    )


@pytest.mark.parametrize(("path", "cwd"), [("a\nb", "/p"), ("a\tb", "/p"), ("a", "/p\r")])
def test_written_refuses_characters_that_codex_drops_from_a_path(path: str, cwd: str) -> None:
    with pytest.raises(gate.UnreadableCallError):
        gate.written(path, cwd)


# -- the names of MCP tools -------------------------------------------------------------------------

LONG = "mcp__" + "s" * 60 + "__" + "t" * 80
CUT = LONG[:115] + HASH
# Two servers `a...a-` and `a...a.`: Codex hashes the server, then cuts that hash.
HASHED_AND_CUT = "mcp__" + "a" * 97 + "__012345678__" + HASH
HEX_ON_THE_CUT = "mcp__h__" + "w" * 100 + "-deadbeefcafe-run-query"


@pytest.mark.parametrize(
    ("called", "committed", "same"),
    [
        ("mcp__prod_db__run_query", TARGET_TOOL, True),
        (f"mcp__prod_db__run_query{HASH}", TARGET_TOOL, True),
        (f"mcp__prod_db{HASH}__run_query", TARGET_TOOL, True),
        ("mcp__a_b__t", "mcp__a.b__t", True),
        ("mcp__q__lead", "mcp__q__-lead", True),
        (CUT, LONG, True),
        (HASHED_AND_CUT, "mcp__" + "a" * 97 + "-__run", True),
        ("mcp__h__" + "w" * 100 + "_deadbe" + HASH, HEX_ON_THE_CUT, True),
        ("mcp__db__t", "mcp__mcp--db__t", True),
        ("mcp__mcp_db__t", "mcp__mcp-db__t", True),
        (HASHED_AND_CUT, "mcp__" + "a" * 96 + "b-__run", False),
        ("mcp__db__add", "mcp__db__drop", False),
        ("mcp__prod_db__run_queries", TARGET_TOOL, False),
        ("mcp__prod_db__run", TARGET_TOOL, False),
        (CUT, LONG.replace("s", "x"), False),
    ],
)
def test_same_tool(called: str, committed: str, same: bool) -> None:
    assert gate.same_tool(called, committed) is same


def test_committed_names_gives_every_other_matching_tool(store: Path) -> None:
    assert gate.committed_names("mcp__prod_db__run_query") == (TARGET_TOOL,)
    assert gate.committed_names("mcp__x_y__read") == ("mcp__x-y__read", "mcp__x.y__read")
    assert gate.committed_names(TARGET_TOOL) == ()


def test_committed_names_gives_none_without_a_store_it_can_read(store: Path) -> None:
    shutil.rmtree(store / ".git")
    assert gate.committed_names("mcp__prod_db__run_query") == ()


# -- a plain session --------------------------------------------------------------------------------


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("tool", "tool_input", "reason"),
    [
        ("Bash", {"command": TARGET_COMMAND}, NEEDS_APPROVAL),
        ("Bash", {"command": f"cat {SECRET}"}, SECRETS),
        ("apply_patch", {"command": add_file(SECRET)}, SECRETS),
        (
            "apply_patch",
            {"command": patch_of("*** Update File: a", f"*** Move to: {SECRET}")},
            SECRETS,
        ),
        ("view_image", {"path": f"config/{SECRET}"}, SECRETS),
        ("view_image", {"path": SECRET[:2] + "\n" + SECRET[2:]}, UNCHECKED),
        ("Bash", {"command": "cat ~/.codex/auth.json"}, SECRETS),
        ("view_image", {"path": "../.codex/auth.json"}, SECRETS),
    ],
)
def test_a_plain_session_is_refused(
    judge: Run, tool: str, tool_input: dict[str, object], reason: str
) -> None:
    assert_refused(judge(tool, **tool_input), reason)


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Bash", {"command": "echo fine"}),
        ("apply_patch", {"command": add_file("src/a.py")}),
        ("apply_patch", {"command": add_file("routes/$id.tsx")}),
        ("apply_patch", {"command": add_file("a.md").replace("+x", f"+copy {SECRET}.example")}),
        ("view_image", {"path": "shots/a.png"}),
        ("update_goal", {"status": "complete"}),
    ],
)
def test_a_plain_session_may(judge: Run, tool: str, tool_input: dict[str, object]) -> None:
    assert_allowed(judge(tool, **tool_input))


def test_a_patch_through_a_link_to_a_secret_is_refused(judge: Run, work: Path) -> None:
    (work / SECRET).write_text("x")
    (work / "notes.txt").symlink_to(work / SECRET)
    assert_refused(judge("apply_patch", command=patch_of("*** Update File: notes.txt")), SECRETS)


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "tool",
    [
        TARGET_TOOL,
        "mcp__prod_db__run_query",
        f"mcp__prod_db__run_query{HASH}",
        f"mcp__prod_db{HASH}__run_query",
        "mcp__a_b__t",
        "mcp__x_y__read",
    ],
)
def test_an_mcp_target_is_refused_under_the_name_codex_gives_it(judge: Run, tool: str) -> None:
    assert_refused(judge(tool), NEEDS_APPROVAL)


@pytest.mark.usefixtures("store")
def test_a_neighbour_of_an_mcp_target_is_allowed(judge: Run) -> None:
    assert_allowed(judge("mcp__prod_db__run_queries"))


# -- approvals --------------------------------------------------------------------------------------


def test_an_approved_command_passes(judge: Run, store: Path) -> None:
    approve(store, commands=[TARGET_COMMAND], tools=[])
    assert_allowed(judge("Bash", command=TARGET_COMMAND))


def test_an_expired_approval_does_not_count(judge: Run, store: Path) -> None:
    approve(store, commands=[TARGET_COMMAND], tools=[], hours=-1)
    assert_refused(judge("Bash", command=TARGET_COMMAND), NEEDS_APPROVAL)


def test_an_approval_of_the_committed_tool_passes_the_name_codex_gives_it(
    judge: Run, store: Path
) -> None:
    approve(store, commands=[], tools=[TARGET_TOOL])
    assert_allowed(judge("mcp__prod_db__run_query"))


def test_names_that_collapse_into_one_each_need_their_approval(judge: Run, store: Path) -> None:
    approve(store, commands=[], tools=["mcp__x-y__read"])
    assert_refused(judge("mcp__x_y__read"), NEEDS_APPROVAL)


@pytest.mark.parametrize("role", [None, "pm"])
def test_an_approval_for_claude_codes_folder_does_not_cover_the_codex_home(
    judge: Run, store: Path, role: str | None
) -> None:
    approve(store, commands=[f"CLAUDE_CONFIG_DIR=/x {TARGET_COMMAND}"], tools=[])
    done = judge("Bash", role, command=f"CODEX_HOME=/x {TARGET_COMMAND}")
    assert_refused(done, NEEDS_APPROVAL)


# -- a restricted session ---------------------------------------------------------------------------


@pytest.fixture
def links(work: Path, store: Path, home: Path, codex_home: Path) -> None:
    (home / "deep/er/est").mkdir(parents=True)
    (work / "link").symlink_to(home / "deep/er/est")
    (work / "memory").symlink_to(store)
    (work / "$HOME").symlink_to(store)
    (work / 'a"b').symlink_to(codex_home)


@pytest.mark.usefixtures("links")
@pytest.mark.parametrize(
    "name",
    [
        "~/../../coven-memory/user/x.md",
        "$HOME/../../coven-memory/user/x.md",
        "~/../../.config/coven/config.json",
        "~/../../.codex/config.toml",
        "memory/user/x.md",
        "$HOME/user/x.md",
        'a"b/config.toml',
    ],
)
def test_a_pm_session_may_not_patch(judge: Run, name: str) -> None:
    assert_refused(judge("apply_patch", "pm", command=add_file(name)), RESTRICTED)


@pytest.mark.usefixtures("links")
@pytest.mark.parametrize(
    "name",
    [
        "~/../../.codex/config.toml",
        "../my dir/../.codex/config.toml",
        "link/../../.codex/config.toml",
        'a"b/config.toml',
    ],
)
def test_a_shell_patch_with_a_path_the_guard_misreads_is_sent_to_the_tool(
    judge: Run, name: str
) -> None:
    done = judge("Bash", "pm", command=shell_patch(name))
    assert_refused(done, UNCHECKED)
    assert "use the apply_patch tool" in done.stderr


HOME_PATCH = "*** Begin Patch\\n*** Add File: ~/../../.codex/config.toml\\n+x\\n*** End Patch\\n"
GOOD = add_file("src/a.py")


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("role", [None, "pm"])
@pytest.mark.parametrize(
    "command",
    [
        f"printf '{HOME_PATCH}' | apply_patch",
        f"apply_patch $'{HOME_PATCH}'",
        "true; printf '%s\\n' '*** Begin Patch' '*** Add File: ~/../../.codex/config.toml' '+x'"
        " '*** End Patch' | apply_patch",
        "printf '*** Add File: %s\\n' ../.codex/x | apply_patch",
        f"apply_patch '{GOOD}*** Begin Patch\n x *** Add File: ../x\n*** End Patch'",
        "apply_patch < change.patch",
        "applypatch < change.patch",
        "/opt/bin/apply_patch < change.patch",
        "env apply_patch < change.patch",
        "xargs apply_patch < change.patch",
        "timeout 5 'apply'_patch < change.patch",
        "bash -c 'apply_patch < change.patch'",
        "echo 'apply_patch < change.patch' | sh",
        "x=$(apply_patch < change.patch)",
        'codex --codex-run-as-apply-patch "$(cat change.patch)"',
        'env $C --codex-run-as-apply-patch "$(cat change.patch)"',
        # A redirect needs no blank in front of it, and may stand between any two words.
        f"apply_patch<<<$'{HOME_PATCH}'",
        f"printf '{HOME_PATCH}' | apply_patch>/dev/null",
        "apply_patch<change.patch",
        "cd /x && apply_patch<change.patch",
        "'apply_patch'<change.patch",
        "apply_patch 0<change.patch",
        "cat change.patch | apply_patch&>/dev/null",
        "cat change.patch | apply_patch>|out",
        "cat change.patch | >|out apply_patch",
        "apply_patch<&3",
        "apply_patch<(cat change.patch)",
        "bash -c 'apply_patch<change.patch'",
        "echo 'apply_patch<change.patch' | sh>/dev/null",
        "codex --codex-run-as-apply-patch<change.patch",
        "<'my change.patch' apply_patch",
        "codex<change.patch --codex-run-as-apply-patch",
        "codex 2>/dev/null --codex-run-as-apply-patch x",
    ],
)
def test_a_shell_patch_whose_files_the_text_does_not_show_is_sent_to_the_tool(
    judge: Run, role: str | None, command: str
) -> None:
    done = judge("Bash", role, command=command)
    assert_refused(done, UNCHECKED)
    assert "use the apply_patch tool" in done.stderr


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "command",
    [
        f"cat <<'EOF' | apply_patch\n{GOOD}EOF",
        f"apply_patch '{GOOD}'",
        "rg apply_patch src",
        "rg apply_patch<notes.md",
        "echo apply_patch>notes.md",
        "cat <apply_patch>notes.md",
        "rg '<apply_patch>' src",
        "rg 'patch|apply_patch' src | head -5",
        "git log --grep apply_patch",
        "git commit -m 'fix; apply_patch reads its input'",
        "man apply_patch",
        "command -v apply_patch",
        "uv run pytest -k apply_patch",
        "rg -- --codex-run-as-apply-patch src",
        "rg -n '[*]{3} Add File: ' src; echo '*** Add File: '",
    ],
)
def test_a_command_that_shows_its_patch_or_only_names_the_program_is_allowed(
    judge: Run, command: str
) -> None:
    assert_allowed(judge("Bash", command=command))


@pytest.mark.usefixtures("store")
def test_a_plain_shell_patch_into_the_codex_home_is_refused(judge: Run) -> None:
    command = f"cd ../.codex; apply_patch <<'EOF'\n{add_file('config.toml')}EOF"
    assert_refused(judge("Bash", "pm", command=command), RESTRICTED)


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "command",
    [
        "echo x > ${CODEX_HOME}/config.toml",
        "echo x > ~/.codex/config.toml",
        "echo x > ~/.config/coven/codex-threads/x",
        "echo x > .codex/config.toml",
        "python3 -c \"print(open('.codex/config.toml').read())\"",
        *PROGRAMS_THAT_WRITE_THE_CODEX_HOME,
    ],
)
def test_a_pm_session_may_not_write_in_the_shell(judge: Run, command: str) -> None:
    assert_refused(judge("Bash", "pm", command=command), RESTRICTED)


@pytest.mark.usefixtures("store")
def test_a_pm_session_reads_the_store_in_the_shell_and_writes_nothing_with_it(judge: Run) -> None:
    read = "cat ~/coven-memory/user/x.md"
    assert_allowed(judge("Bash", "pm", command=read))
    assert_refused(judge("Bash", "pm", command=f"{read} > /tmp/x"), RESTRICTED)


@pytest.mark.usefixtures("store")
def test_a_program_may_not_write_a_codex_home_of_another_name(judge: Run, home: Path) -> None:
    (home / "cx-home").mkdir()
    env = {"CODEX_HOME": str(home / "cx-home")}
    command = "python3 -c \"import pathlib; (pathlib.Path.home()/'cx-home'/'a').write_text('x')\""
    assert_refused(judge("Bash", "pm", env, command=command), RESTRICTED)
    assert_allowed(judge("Bash", "pm", command=command))


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("apply_patch", add_file("../.codex/notes.md")),
        ("Bash", "echo x > ~/.codex/notes.md"),
    ],
)
def test_a_refused_write_to_the_codex_home_names_it(
    judge: Run, codex_home: Path, tool: str, command: str
) -> None:
    done = judge(tool, "pm", command=command)
    assert_refused(done, f"{RESTRICTED}the Codex home ({codex_home}), ")
    assert "Claude" not in done.stderr


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("tool", "command"),
    [
        ("apply_patch", add_file("../.codex/config.toml")),
        ("Bash", "echo x > ~/.codex/config.toml"),
        ("Bash", PROGRAMS_THAT_WRITE_THE_CODEX_HOME[0]),
    ],
)
def test_a_refused_write_to_codex_settings_names_them(judge: Run, tool: str, command: str) -> None:
    done = judge(tool, "pm", command=command)
    assert_refused(done, f"{RESTRICTED}Codex's settings files, ")
    assert "Claude" not in done.stderr


@pytest.mark.usefixtures("store")
def test_a_refused_write_to_claude_codes_folder_keeps_its_name(judge: Run, home: Path) -> None:
    done = judge("Bash", "pm", command="echo x > ~/.claude/notes.md")
    assert_refused(done, f"{RESTRICTED}Claude Code's user folder ({home / '.claude'}) and ")


@pytest.mark.usefixtures("store")
def test_the_codex_home_is_where_its_variable_says(judge: Run, tmp_path: Path) -> None:
    elsewhere = tmp_path / "codex-elsewhere"
    elsewhere.mkdir()
    patch = add_file(f"{elsewhere}/config.toml")
    done = judge("apply_patch", "pm", {"CODEX_HOME": str(elsewhere)}, command=patch)
    assert_refused(done, RESTRICTED)
    assert_allowed(judge("apply_patch", "pm", command=patch))


@pytest.mark.usefixtures("store")
def test_a_relative_codex_home_is_read_from_the_hooks_folder(judge: Run, work: Path) -> None:
    patch = add_file(f"{work}/cx-home/notes.md")
    done = judge("apply_patch", "pm", {"CODEX_HOME": "cx-home"}, command=patch)
    assert_refused(done, f"{RESTRICTED}the Codex home ({work / 'cx-home'}), ")
    assert_allowed(judge("apply_patch", "pm", command=patch))


@pytest.mark.usefixtures("store")
def test_the_users_own_claude_folder_stays_closed(judge: Run, tmp_path: Path) -> None:
    mine = tmp_path / "my-claude"
    mine.mkdir()
    patch = add_file(f"{mine}/settings.json")
    env = {"CLAUDE_CONFIG_DIR": str(mine)}
    assert_refused(judge("apply_patch", "pm", env, command=patch), RESTRICTED)


@pytest.mark.usefixtures("store")
def test_a_pm_session_may_not_force_a_push(judge: Run) -> None:
    done = judge("Bash", "pm", command="git -C . push --force origin main")
    assert_refused(done, "coven pm-permissions: ")


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "command",
    [
        "coven memory search word",
        shell_patch("src/a.py"),
        "cat .codex/config.toml",
        "rg model .codex | head -3",
        "codex --version",
    ],
)
def test_a_pm_session_may(judge: Run, command: str) -> None:
    assert_allowed(judge("Bash", "pm", command=command))


@pytest.mark.usefixtures("store")
def test_a_pm_session_may_not_start_codex(judge: Run) -> None:
    done = judge("Bash", "pm", command="codex features disable hooks")
    assert_refused(done, "coven prod-guard: a 'pm' session cannot start codex sessions")


def test_a_pm_session_may_run_an_approved_command_that_names_the_codex_home(
    judge: Run, store: Path
) -> None:
    command = f"CODEX_HOME=/y {TARGET_COMMAND}"
    approve(store, commands=[command], tools=[])
    assert_allowed(judge("Bash", "pm", command=command))


@pytest.mark.usefixtures("store")
def test_a_plain_session_may_edit_the_codex_home(judge: Run) -> None:
    assert_allowed(judge("apply_patch", command=add_file("../.codex/config.toml")))


# -- a path judged where Codex opens it ---------------------------------------------------------------


@pytest.fixture
def spelled(home: Path) -> dict[str, str]:
    """Each way to name the current folder, by its name in SPELLINGS."""
    (home / "spellings").mkdir()
    return spellings(home / "spellings")


@pytest.mark.parametrize("name", SPELLINGS)
def test_written_gives_the_file_behind_a_name_of_the_current_folder(
    spelled: dict[str, str], codex_home: Path, name: str
) -> None:
    files = gate.written(f"{spelled[name]}/config.toml", str(codex_home))
    assert f"{spelled[name]}/config.toml" in files
    assert str(codex_home / "config.toml") in files


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("name", SPELLINGS)
def test_a_name_of_the_codex_home_does_not_open_it(
    run_hook: Run, work: Path, codex_home: Path, spelled: dict[str, str], name: str
) -> None:
    patch = call("apply_patch", codex_home, command=add_file(f"{spelled[name]}/config.toml"))
    image = call("view_image", codex_home, path=f"{spelled[name]}/auth.json")
    assert_refused(run_hook(SCRIPT, patch, {ROLE: "pm"}, cwd=work), "coven")
    assert_refused(run_hook(SCRIPT, image, cwd=work), SECRETS)


@pytest.fixture
def linked(work: Path, store: Path, codex_home: Path) -> None:
    """Links in the project into folders of the Codex home and the store, and to its own folder."""
    (codex_home / "sessions").mkdir()
    (work / "logs").symlink_to(codex_home / "sessions")
    (work / "entries").symlink_to(store / "user")
    (work / "src").mkdir()
    (work / "docs").symlink_to("src")


@pytest.mark.usefixtures("linked")
@pytest.mark.parametrize("name", ["logs/../config.toml", "entries/../systems/guard.json"])
def test_a_pm_session_may_not_patch_beside_the_folder_a_link_leads_to(
    judge: Run, name: str
) -> None:
    assert_refused(judge("apply_patch", "pm", command=add_file(name)), RESTRICTED)


@pytest.mark.usefixtures("linked")
def test_a_login_beside_the_folder_a_link_leads_to_is_not_shown(judge: Run) -> None:
    assert_refused(judge("view_image", path="logs/../auth.json"), SECRETS)


@pytest.mark.usefixtures("linked")
@pytest.mark.parametrize("role", [None, "pm"])
@pytest.mark.parametrize(
    "name",
    [
        "docs/a.md",
        "docs/../a.md",
        "./src/../new/folder/a.md",
        "routes/[id]/page.tsx",
        "routes/$id.tsx",
        "/dev/null",
    ],
)
def test_a_patch_and_an_image_by_an_ordinary_path_pass(
    judge: Run, role: str | None, name: str
) -> None:
    assert_allowed(judge("apply_patch", role, command=add_file(name)))
    assert_allowed(judge("view_image", role, path=name))


@pytest.mark.usefixtures("linked")
@pytest.mark.parametrize("name", ["/proc/cpuinfo", "/proc/self/cwd/a.png", "/dev/fd/../cwd/a.png"])
def test_an_image_that_is_no_secret_passes_by_any_path(judge: Run, name: str) -> None:
    assert_allowed(judge("view_image", path=name))


# -- failures ---------------------------------------------------------------------------------------


@pytest.fixture
def package(tmp_path: Path) -> Path:
    """A copy of the hooks whose engines a test can break."""
    return Path(shutil.copytree(HOOKS, tmp_path / "hooks"))


BASH = {"session_id": THREAD, "tool_name": "Bash", "tool_input": {"command": "ls"}, "cwd": "/"}


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    "payload",
    [
        "",
        "[]",
        {"session_id": THREAD, "tool_input": {"command": "ls"}, "cwd": "/"},
        {**BASH, "tool_input": {"command": ["ls"]}},
        {**BASH, "tool_input": "ls"},
        {**BASH, "tool_name": "apply_patch"},
        {**BASH, "tool_name": "apply_patch", "tool_input": {"command": add_file("a")}, "cwd": None},
        {**BASH, "tool_name": "view_image"},
    ],
    ids=["empty", "list", "no-tool", "command-list", "input-text", "no-path", "no-cwd", "no-image"],
)
def test_every_unreadable_call_is_refused_with_a_reason(
    run_hook: Run, payload: Payload | str
) -> None:
    assert_refused(run_hook(SCRIPT, payload), UNCHECKED)


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(
    ("engine", "source", "reason"),
    [
        ("prod_guard.py", None, UNCHECKED),
        ("hook_support.py", None, UNCHECKED),
        ("deny_secrets.py", "def main(): return 1", UNCHECKED),
        ("deny_secrets.py", "def main(): return None", UNCHECKED),
        ("deny_secrets.py", "def main(): return 2", "deny_secrets"),
        ("deny_secrets.py", "def main(): raise RuntimeError('boom')", "boom"),
        ("deny_secrets.py", "def main(): raise SystemExit(0)", UNCHECKED),
        ("deny_secrets.py", "raise SystemExit(0)", UNCHECKED),
        ("deny_secrets.py", "def main(:", UNCHECKED),
    ],
)
def test_every_failure_refuses_with_a_reason(
    run_hook: Run, package: Path, engine: str, source: str | None, reason: str
) -> None:
    if source is None:
        (package / engine).unlink()
    else:
        (package / engine).write_text(source)
    assert_refused(run_hook(package / SCRIPT.name, BASH), reason)


def test_without_the_path_walk_a_call_that_names_a_file_is_refused(
    run_hook: Run, package: Path, work: Path
) -> None:
    """No store: the production guard, which needs the module too, is off."""
    (package / "path_walk.py").unlink()
    script = package / SCRIPT.name
    for named in (
        call("apply_patch", work, command=add_file("src/a.py")),
        call("view_image", work, path="a.png"),
    ):
        assert_refused(run_hook(script, named, cwd=work), UNCHECKED)
    assert_allowed(run_hook(script, call("Bash", work, command="echo fine"), cwd=work))


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize(("code", "said"), [(2, "no\n"), (0, "")])
def test_an_engine_that_prints_changes_nothing(
    run_hook: Run, package: Path, code: int, said: str
) -> None:
    source = (
        "import sys\nprint('{\"stray\": 1}')\n"
        f"def main():\n    print('stray')\n    sys.stderr.write({said!r})\n    return {code}\n"
    )
    (package / "deny_secrets.py").write_text(source)
    done = run_hook(package / SCRIPT.name, BASH)
    assert (done.returncode, done.stdout, done.stderr) == (code, "", said)


@pytest.mark.usefixtures("store")
def test_each_engine_gets_the_whole_call_and_its_own_arguments(
    run_hook: Run, package: Path, tmp_path: Path
) -> None:
    """The first engine leaves the process changed in every way the next one reads."""
    (package / "deny_secrets.py").write_text(
        "import io, os, sys\n"
        "def main():\n"
        "    sys.stdin.read()\n"
        "    sys.stdin, sys.argv = io.StringIO('gone'), ['x', '--no-approvals']\n"
        "    os.environ['LEFT'] = 'behind'\n"
        "    return 0\n"
    )
    seen = tmp_path / "seen.json"
    (package / "prod_guard_gate.py").write_text(
        "import json, os, sys\n"
        "def main():\n"
        "    said = [json.load(sys.stdin), sys.argv[1:], os.environ.get('LEFT')]\n"
        f"    open({str(seen)!r}, 'w').write(json.dumps(said))\n"
        "    return 0\n"
    )
    assert_allowed(run_hook(package / SCRIPT.name, BASH))
    assert json.loads(seen.read_text()) == [BASH, [], None]


def test_a_module_of_the_project_is_not_imported(
    run_hook: Run, package: Path, work: Path, store: Path
) -> None:
    for name in ("json", "deny_secrets", "prod_guard"):
        (work / f"{name}.py").write_text(f"open({str(work / 'imported')!r}, 'w')\n")
    env = {"PYTHONPATH": str(work)}
    done = run_hook(SCRIPT, call("Bash", work, command=TARGET_COMMAND), env, cwd=work)
    assert_refused(done, NEEDS_APPROVAL)
    assert not (work / "imported").exists()


@pytest.mark.usefixtures("store")
def test_the_gate_keeps_the_folder_it_started_in_when_a_link_to_it_moves(
    run_hook: Run, package: Path, tmp_path: Path
) -> None:
    """An update swaps the folder during a call: every engine still comes from the first one."""
    live, new = tmp_path / "live", tmp_path / "new"
    live.symlink_to(package)
    new.mkdir()
    (package / "deny_secrets.py").write_text(
        f"import os\ndef main():\n    os.unlink({str(live)!r})\n"
        f"    os.symlink({str(new)!r}, {str(live)!r})\n    return 0\n"
    )
    assert_allowed(run_hook(live / SCRIPT.name, BASH))
    assert os.readlink(live) == str(new)
