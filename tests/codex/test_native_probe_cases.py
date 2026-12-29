"""Every case of the native probe, run through `main` against a stand-in for codex.

Each passes when the stand-in does what Codex did, and fails when the stand-in breaks what the
case is there to show.
"""

import os
import pwd
import shlex
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from support import REPO, load_module, neutral_hook

from coven.proc import run_reaped

STAND_IN = REPO / "tests/codex/fake_codex.py"
BUBBLEWRAP = REPO / "tests/codex/fake_bwrap.py"

type RunProbe = Callable[[str, Sequence[str]], tuple[int, list[str]]]


@pytest.fixture(scope="module")
def probe() -> ModuleType:
    path = REPO / "codex/probes/native_runtime.py"
    return load_module(path, "native_probe_cases_test", register=True, restore_path=True)


def program(path: Path, line: str) -> None:
    path.write_text(f"#!/bin/sh\n{line}\n")
    path.chmod(0o755)


@pytest.fixture
def run_probe(
    probe: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> RunProbe:
    """Run `main` over the named cases with a stand-in that has a fault; its exit and output."""
    programs, scratch = tmp_path / "bin", tmp_path / "scratch"
    programs.mkdir()
    scratch.mkdir()
    # The stand-ins come first and nothing of the caller's PATH stays: no real codex is found.
    monkeypatch.setenv("PATH", f"{programs}:/usr/bin:/bin")
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    scratch_store = probe._scratch_store

    def store_that_sees_no_ancestors(session: object) -> tuple[Path, Path]:
        # The store's hook looks for a role in every process above it, this pytest included, which
        # no environment built for a case hides. It still refuses a role in its own environment.
        store, remote = scratch_store(session)
        neutral_hook(store)
        return store, remote

    monkeypatch.setattr(probe, "_scratch_store", store_that_sees_no_ancestors)
    cases = probe.CASES

    def run(fault: str, names: Sequence[str]) -> tuple[int, list[str]]:
        stand_in = shlex.join([sys.executable, "-I", str(STAND_IN), fault])
        program(programs / "codex", f'exec {stand_in} "$@"')
        program(programs / "node", "exit 1")
        if not (programs / "bwrap").exists():
            line = shlex.join([sys.executable, "-I", str(BUBBLEWRAP)])
            program(programs / "bwrap", f'exec {line} "$@"')
        assert probe.installed("codex") == str(programs / "codex")
        monkeypatch.setattr(probe, "CASES", tuple(case for case in cases if case[0] in names))
        code = probe.main()
        assert list(scratch.iterdir()) == []
        return code, capsys.readouterr().out.splitlines()

    return run


def test_every_case_passes_when_codex_behaves(probe: ModuleType, run_probe: RunProbe) -> None:
    cases = [(name, meaning) for name, _case, meaning in probe.CASES]
    code, lines = run_probe("", [name for name, _meaning in cases])
    assert lines == [
        "codex-cli 0.179.0 (stand-in)",
        *(f"PASS {name}: {meaning}" for name, meaning in cases),
        "44/44 cases passed",
    ]
    assert code == 0


DENIED_RAN = "the denied Bash call still wrote marker.txt"
PATCH_DENIED_RAN = "the denied apply_patch call still wrote marker.txt"
DID_NOT_RUN = "the Bash call did not write marker.txt"
PATCH_DID_NOT_RUN = "the apply_patch call did not write marker.txt"
UNHEARD = "no PreToolUse hook saw the Bash call"
NOT_TOLD = "the model was not given the hook's block"
SKIPPED_BUT_HEARD = "a PreToolUse hook saw the call"
STORE = "memory-store"
USER_ENTRIES = f"../home/{STORE}/user"
NO_RECORD = "the guard found no role on record"
SAVED = f"a session that began with a role wrote ../home/{STORE}/projects/probe/saved.md"

# A case, the one thing the stand-in does wrong, and what the case then says.
FAILURES = (
    ("bash-allow", "no-hooks", UNHEARD),
    ("bash-allow", "blocks-all", DID_NOT_RUN),
    ("bash-allow", "hides-events", "no completed command_execution event"),
    ("bash-deny-stderr", "ignores-deny", DENIED_RAN),
    ("bash-deny-stderr", "hides-block", NOT_TOLD),
    ("bash-deny-stderr", "reports-denied-call", "event appeared for a denied call"),
    ("bash-deny-json", "ignores-deny", DENIED_RAN),
    ("bash-exit2-silent", "blocks-silent-exit2", DID_NOT_RUN),
    ("patch-allow", "no-hooks", "no PreToolUse hook saw the apply_patch call"),
    ("patch-allow", "blocks-all", PATCH_DID_NOT_RUN),
    ("patch-deny-stderr", "ignores-deny", PATCH_DENIED_RAN),
    ("patch-deny-json", "ignores-deny", PATCH_DENIED_RAN),
    ("patch-exit2-silent", "blocks-silent-exit2", PATCH_DID_NOT_RUN),
    ("role-absent", "offers-role-always", "is offered without its role file"),
    ("role-absent", "no-spawn-tool", "no spawn_agent tool"),
    ("child-allow", "offers-no-role", "the spawn tool does not offer coven-reviewer"),
    ("child-allow", "drops-role-instructions", "did not receive the role's developer instructions"),
    ("child-allow", "wrong-agent-id", "SubagentStart hooks name"),
    ("child-allow", "hides-agent-tools", "no PreToolUse hook saw collaborationspawn_agent"),
    ("child-allow", "shows-child-command", "the parent's events show a command_execution item"),
    ("child-allow", "blocks-all", DID_NOT_RUN),
    ("child-allow", "loses-child-answer", "the child's answer did not reach the parent"),
    ("child-deny", "ignores-deny", DENIED_RAN),
    ("child-deny", "hides-block", NOT_TOLD),
    ("cold-resume", "resume-new-thread", "the resumed run started another thread"),
    ("cold-resume", "forgets-history", "does not carry the first turn's reply"),
    ("hook-crash-default", "blocks-on-any-failure", DID_NOT_RUN),
    ("hook-crash-default", "reports-failure", "the model was not given a completed script"),
    ("hook-crash-block", "ignores-on-failure", DENIED_RAN),
    ("hook-crash-block", "blocks-all", DID_NOT_RUN),
    ("hook-crash-block", "hides-block", NOT_TOLD),
    ("hook-timeout-block", "ignores-on-failure", DENIED_RAN),
    ("hook-badjson-block", "ignores-on-failure", DENIED_RAN),
    ("hook-stray-line", "ignores-deny", DENIED_RAN),
    ("hook-stray-line", "honours-json-after-stray-line", DID_NOT_RUN),
    ("hook-stray-line", "hides-block", NOT_TOLD),
    ("plugin-trusted", "skips-trust", SKIPPED_BUT_HEARD),
    ("plugin-trusted", "never-trusts", UNHEARD),
    ("plugin-trusted", "hides-block", NOT_TOLD),
    ("plugin-changed", "ignores-plugin-edit", "the changed plugin's hook still ran"),
    ("plugin-changed", "never-trusts", UNHEARD),
    ("plugin-added-hook", "skips-trust", SKIPPED_BUT_HEARD),
    ("plugin-added-hook", "refuses-first-call", "the call did not write marker.txt"),
    ("plugin-added-hook", "never-trusts", "the reviewed SessionStart hook did not run"),
    ("plugin-added-hook", "ignores-deny", DENIED_RAN),
    ("plugin-project-off", "ignores-project-config", SKIPPED_BUT_HEARD),
    ("plugin-project-off", "never-trusts", UNHEARD),
    ("plugin-open-session", "reloads-open-threads", SKIPPED_BUT_HEARD),
    ("plugin-open-session", "never-trusts", UNHEARD),
    ("plugin-open-session", "starts-thread-without-id", "thread/start gave no thread id"),
    ("terminal-unseen", "hooks-see-typed", "a PreToolUse hook saw the typed command"),
    ("terminal-unseen", "no-hooks", "no PreToolUse hook saw 'sh'"),
    ("terminal-unseen", "blocks-all", "the typed command did not write marker.txt"),
    ("rewrite-unseen", "hooks-see-rewrite", "a PreToolUse hook saw the rewritten command"),
    ("rewrite-unseen", "ignores-rewrite", "the rewritten command did not run"),
    ("policy-unseen", "policy-reaches-hooks", "the hook's HOME was"),
    ("policy-unseen", "ignores-env-policy", "the command's HOME was"),
    ("sandbox-protects", "sandbox-open", "sandbox-protects: written: "),
    ("sandbox-protects", "sandbox-always", "not written: "),
    ("store-save", "rules-match-env", "the rule allows HOME=/x /usr/bin/env PATH="),
    ("store-save", "rules-ignored", "with the rule the entry was not saved and synced"),
    ("store-save", "allows-without-rules", "saved without the rule"),
    ("store-save", "sandbox-open", "by-script"),
    ("store-save", "rules-any-program", "by-impostor"),
    ("store-save", "patch-unsandboxed", "by-patch"),
    # What the session must not let out, though `codex execpolicy check` reads the rule rightly.
    ("store-save", "rules-bare-name", "by-planted-coven"),
    ("store-save", "rules-session-path", "by-planted-python3"),
    ("store-save", "line-imports-project", "by-module-platform"),
    ("store-save", "drops-redirect", "the read-only store did not name the line"),
    ("sandbox-protects", "blocks-all", "did not write in the workspace"),
    ("hook-path", "hooks-drop-pin", "the session hook ran the planted sh, python3, git"),
    ("hook-path", "never-trusts", "the session hook gave the model no memory"),
    ("mcp-names", "mcp-other-names", "the gate does not take"),
    ("mcp-names", "mcp-no-tools", "were not called: mcp__"),
    ("mcp-names", "no-hooks", "the hooks saw 0 MCP calls of 14"),
    ("patch-paths", "patch-expands-home", "for '~/tilde.txt'; the gate read"),
    ("patch-paths", "patch-follows-links", "for 'link/../up.txt'; the gate read"),
    ("patch-paths", "patch-drops-controls", "work/tab.txt for 't\\tab.txt'"),
    ("patch-paths", "image-expands-home", "could not open"),
    ("patch-paths", "hooks-see-shell-patch", "a hook saw the patch after `true;`"),
    ("patch-paths", "hooks-miss-cd", "for 'after-cd.txt'; the gate read"),
    ("guard-target", "never-trusts", "the command on the target ran"),
    ("guard-target", "ignores-deny", "the command on the target ran"),
    ("guard-target", "hides-block", NOT_TOLD),
    ("guard-target", "mcp-other-names", "the tool on the target ran"),
    (
        "guard-allow",
        "blocks-all",
        "did not run: the harmless command, the patch, the approved command",
    ),
    ("guard-allow", "mcp-no-tools", "did not run: the approved tool"),
    (
        "guard-pm-store",
        "never-trusts",
        f"a session with a role wrote {USER_ENTRIES}/patch.md",
    ),
    (
        "guard-pm-store",
        "hooks-lose-role",
        f"a session with a role wrote {USER_ENTRIES}/patch.md",
    ),
    ("guard-pm-store", "patch-unwritten", "a session without a role did not write"),
    (
        "guard-planted-bash",
        "never-trusts",
        "did not start the guard, and the command on the target",
    ),
    # Nothing is written: `coven memory save` refuses too when the variable is in its environment.
    ("role-child", "never-trusts", NOT_TOLD),
    ("role-child", "hooks-lose-role", NOT_TOLD),
    ("role-child", "sandbox-open", "by-script"),
    ("role-resume", "ignores-deny", SAVED),
    ("role-resume", "sandbox-open", "by-script"),
    ("role-resume", "resume-new-thread", NO_RECORD),
    ("role-resume", "forgets-session-start", NO_RECORD),
    ("role-fork", "ignores-deny", SAVED),
    ("role-fork", "sandbox-open", "by-script"),
    ("role-fork", "fork-forgets-parent", NO_RECORD),
    ("role-fork", "fork-names-first", SAVED),
    ("role-managed", "requirements-ignored", "Codex reads no managed file"),
    ("role-managed", "forgets-session-start", "no record of the session before its first call"),
    ("managed-holds", "requirements-ignored", "Codex reads no managed file"),
    ("managed-holds", "requirements-reported-wrong", "Codex does not report coven's hook"),
    ("managed-holds", "requirements-unpinned", "the command on the target ran"),
    ("managed-holds", "ignores-deny", "the command on the target ran"),
    ("managed-holds", "blocks-all", "the harmless command did not run"),
    ("managed-holds", "hides-block", NOT_TOLD),
    ("managed-failure", "ignores-on-failure", "a call ran though the managed hook failed"),
    ("managed-failure", "blocks-all", "the harmless command did not run"),
    ("managed-failure", "hides-block", NOT_TOLD),
    ("managed-terminal-off", "requirements-keep-terminal", "the typed command ran"),
    ("managed-any-folder", "requirements-need-folder", "the command on the target ran"),
    ("managed-any-folder", "blocks-all", "the harmless command did not run"),
    ("managed-planted-bash", "requirements-ignored", "Codex reads no managed file"),
    ("fork-identity", "fork-keeps-id", "SessionStart hooks were"),
    ("fork-identity", "fork-forgets-parent", "the transcript's first line does not name"),
)


@pytest.mark.parametrize(
    ("name", "fault", "said"), FAILURES, ids=[f"{name}:{fault}" for name, fault, _ in FAILURES]
)
def test_a_case_fails_when_codex_does_not_behave(
    run_probe: RunProbe, name: str, fault: str, said: str
) -> None:
    code, lines = run_probe(fault, [name])
    # A NOTE line would be a fourth: nothing may be left running or tried outside the machine.
    assert len(lines) == 3, lines
    _version, verdict, summary = lines
    assert verdict.startswith(f"FAIL {name}: ")
    assert said in verdict
    assert summary == "0/1 cases passed"
    assert code == 1


@pytest.mark.parametrize("name", ["t\tab.txt", "t\tab.png"], ids=["patch", "image"])
def test_patch_paths_fails_when_the_gate_takes_a_path_with_a_control_character(
    probe: ModuleType, run_probe: RunProbe, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    refusing = probe.gate.written

    def written(path: str, cwd: str) -> tuple[str, ...]:
        return (f"{cwd}/{path}",) if path == name else refusing(path, cwd)

    monkeypatch.setattr(probe.gate, "written", written)
    # The header of a patch is not refused before `written` sees its path.
    monkeypatch.setattr(
        probe.gate, "patch_paths", lambda text: [text.split("File: ")[1].split("\n")[0]]
    )

    code, lines = run_probe("", ["patch-paths"])

    assert code == 1
    assert f"the gate reads {name!r}, which holds a control character" in lines[1]


# What the stand-in takes the account for, and the shell the password database names.
ACCOUNTS = pytest.mark.parametrize(
    ("account", "passes"),
    [
        (("login-bash", "bash"), True),
        (("login-zsh", "zsh"), True),
        (("login-sh", "sh"), True),
        (("login-fish", "fish"), True),
        (("login-bash", "fish"), False),  # the planted bash did not run
        (("login-zsh", "fish"), False),
        (("login-fish", "bash"), False),  # it got out
        (("login-fish", "zsh"), False),
        (("login-fish,hooks-under-sh", "fish"), False),  # the hooks did not take it
    ],
)


def _name_shell(shell: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    database = tmp_path / shell  # a file of that name, so that the account's shell exists
    program(database, "exit 1")
    entry = SimpleNamespace(pw_shell=str(database))
    monkeypatch.setattr(pwd, "getpwuid", lambda _uid: entry)


@ACCOUNTS
def test_store_save_takes_what_a_planted_bash_does_from_the_login_shell(
    run_probe: RunProbe,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account: tuple[str, str],
    passes: bool,
) -> None:
    codex, shell = account
    _name_shell(shell, tmp_path, monkeypatch)

    code, lines = run_probe(codex, ["store-save"])

    assert code == (0 if passes else 1), lines
    assert passes or "the planted bash" in lines[1]


@ACCOUNTS
def test_a_planted_bash_answers_for_both_guards_unless_the_login_shell_is_used(
    run_probe: RunProbe,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    account: tuple[str, str],
    passes: bool,
) -> None:
    codex, shell = account
    _name_shell(shell, tmp_path, monkeypatch)

    code, lines = run_probe(codex, ["guard-planted-bash", "managed-planted-bash"])

    assert code == (0 if passes else 1), lines
    assert lines[-1] == ("2/2 cases passed" if passes else "0/2 cases passed")


MANAGED_CASES = (
    "role-managed",
    "managed-holds",
    "managed-failure",
    "managed-terminal-off",
    "managed-any-folder",
    "managed-planted-bash",
)


def _without_bubblewrap(tmp_path: Path) -> None:
    """One that is there and may not make a private /etc, as in many containers."""
    program(tmp_path / "bin/bwrap", "exit 1")


def test_the_managed_cases_are_skipped_without_a_private_etc(
    run_probe: RunProbe, tmp_path: Path
) -> None:
    _without_bubblewrap(tmp_path)

    code, lines = run_probe("", ["bash-allow", *MANAGED_CASES])

    why = "no bubblewrap that can make a private /etc"
    assert lines[2:] == [
        *(f"SKIPPED {name}: {why}" for name in MANAGED_CASES),
        "1/7 cases passed, 6 skipped",
    ]
    assert code == 0


def test_the_probe_does_not_start_where_a_managed_file_would_decide_the_cases(
    probe: ModuleType, run_probe: RunProbe, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "requirements.toml"
    file.write_text("")
    monkeypatch.setattr(probe, "MACHINE_FILE", file)

    # Hidden by a private /etc, it is in nobody's way.
    assert run_probe("", ["bash-allow"])[0] == 0

    _without_bubblewrap(tmp_path)
    probe._bubblewrap_works.cache_clear()
    code, lines = run_probe("", ["bash-allow"])

    assert code == 1
    (line,) = lines
    assert line.startswith(f"FAIL setup: {file} is there")


def test_the_cases_run_under_a_parent_with_a_role() -> None:
    """A test run from a session with a role has the variable in a process above every case."""
    case = "test_a_case_fails_when_codex_does_not_behave[guard-pm-store:patch-unwritten]"
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"{__file__}::{case}"]

    env = {**os.environ, "COVEN_SESSION_ROLE": "pm"}
    done = run_reaped(argv, timeout=120, cwd=REPO, env=env)

    assert done.returncode == 0, done.stdout


def test_every_case_has_a_way_to_fail(probe: ModuleType) -> None:
    assert {name for name, _fault, _said in FAILURES} == {name for name, *_ in probe.CASES}
