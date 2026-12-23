import os
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest
import test_proc
from memory_support import Lab, load_hook

from coven.memory import entries

HOOK = Path(__file__).resolve().parents[2] / "hooks" / "memory_pre_commit.py"
ORIGIN = "origin: https://example.com/team/app.git"


@pytest.fixture(scope="module")
def hook() -> ModuleType:
    return load_hook("memory_pre_commit")


@pytest.fixture(autouse=True)
def no_ancestor_role(hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The ancestor walk reads an empty fake /proc, whatever the real process tree holds."""
    empty = tmp_path / "empty-proc"
    empty.mkdir()
    monkeypatch.setattr(hook, "PROC_ROOT", empty)


class Repo:
    """A git repo the hook runs in; its top folder is the working directory, as under git."""

    def __init__(self, path: Path, lab: Lab) -> None:
        self.path = path
        self.git = lambda *args: lab.git(path, *args)

    def stage(self, relative: str, text: str) -> None:
        target = self.path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        self.git("add", relative)


@pytest.fixture
def repo(tmp_path: Path, lab: Lab, monkeypatch: pytest.MonkeyPatch) -> Repo:
    path = tmp_path / "store"
    path.mkdir()
    lab.git(path, "init", "-q")
    monkeypatch.chdir(path)
    return Repo(path, lab)


def refuses(
    hook: ModuleType,
    repo: Repo,
    capsys: pytest.CaptureFixture[str],
    token: str,
    name: str,
) -> None:
    repo.stage("user/note.md", f"---\nname: n\ndescription: d\n---\nsee {token} here\n")
    assert hook.main() == 1
    err = capsys.readouterr().err
    assert name in err
    assert "user/note.md:5" in err
    assert token not in err
    assert not (repo.path / "user" / "INDEX.md").exists()


def test_pre_commit_refuses_github_token(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "ghp_" + "aB3d" * 9, "GitHub token")


def test_pre_commit_refuses_github_fine_grained_token(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "github_pat_" + "x1Y2" * 6, "GitHub fine-grained token")


def test_pre_commit_refuses_api_key(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "sk-" + "ab12" * 6, "API key (sk-)")


def test_pre_commit_refuses_aws_access_key(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "AKIA" + "ABCD1234EFGH5678", "AWS access key")


def test_pre_commit_refuses_slack_token(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "xoxb-" + "1234567890-abcdef", "Slack token")


def test_pre_commit_refuses_private_key(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "-----BEGIN " + "RSA PRIVATE KEY-----", "private key")


def test_pre_commit_refuses_a_token_glued_to_a_name(hook, repo, capsys) -> None:
    refuses(hook, repo, capsys, "MY_TOKEN_ghp_" + "aB3d" * 9, "GitHub token")


def test_sk_pattern_ignores_risk_assessment(hook, repo, capsys) -> None:
    prose = "risk-assessment-2024-quarterly-review and task-1234567890123456789012345 and sk-no-digits-here-at-all-in-this-one"
    repo.stage("user/note.md", f"---\nname: n\ndescription: d\n---\n{prose}\n")
    assert hook.main() == 0
    assert capsys.readouterr().err == ""


def test_pre_commit_refuses_pm_role(hook, repo, capsys, monkeypatch) -> None:
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    monkeypatch.setenv("COVEN_SESSION_ROLE", "pm")
    assert hook.main() == 1
    err = capsys.readouterr().err
    assert "COVEN_SESSION_ROLE" in err
    assert not (repo.path / "user" / "INDEX.md").exists()


@pytest.mark.parametrize("role", ["", "x", "gm", "PM", "pm2"])
def test_pre_commit_refuses_any_set_role(hook, repo, capsys, monkeypatch, role) -> None:
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    monkeypatch.setenv("COVEN_SESSION_ROLE", role)
    assert hook.main() == 1
    assert "COVEN_SESSION_ROLE" in capsys.readouterr().err
    assert not (repo.path / "user" / "INDEX.md").exists()


def test_pre_commit_allows_an_unset_role(hook, repo, monkeypatch) -> None:
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    monkeypatch.delenv("COVEN_SESSION_ROLE", raising=False)
    assert hook.main() == 0


def fake_proc(root: Path, chain: dict[int, tuple[int, str | None]]) -> None:
    """A fake /proc: pid -> (parent pid, role or None)."""
    for pid, (parent, role) in chain.items():
        folder = root / str(pid)
        folder.mkdir(parents=True)
        (folder / "status").write_text(f"Name:\tx\nPPid:\t{parent}\n")
        env = b"HOME=/x\0" + (f"COVEN_SESSION_ROLE={role}\0".encode() if role is not None else b"")
        (folder / "environ").write_bytes(env)


def test_pre_commit_refuses_when_an_ancestor_has_the_role(
    hook, repo, capsys, tmp_path, monkeypatch
) -> None:
    proc = tmp_path / "proc"
    me = os.getpid()
    fake_proc(proc, {me: (500, None), 500: (400, None), 400: (1, "pm")})
    monkeypatch.setattr(hook, "PROC_ROOT", proc)
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    assert hook.main() == 1
    assert "COVEN_SESSION_ROLE" in capsys.readouterr().err


def test_pre_commit_refuses_when_an_ancestor_has_the_role_set_to_nothing(
    hook, repo, capsys, tmp_path, monkeypatch
) -> None:
    proc = tmp_path / "proc"
    fake_proc(proc, {os.getpid(): (500, None), 500: (400, None), 400: (1, "")})
    monkeypatch.setattr(hook, "PROC_ROOT", proc)
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    assert hook.main() == 1
    assert "COVEN_SESSION_ROLE" in capsys.readouterr().err


def test_pre_commit_allows_ancestors_without_the_role(hook, repo, tmp_path, monkeypatch) -> None:
    proc = tmp_path / "proc"
    fake_proc(proc, {os.getpid(): (500, None), 500: (1, None)})
    monkeypatch.setattr(hook, "PROC_ROOT", proc)
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    assert hook.main() == 0


def test_pre_commit_refuses_a_gm_process_under_a_pm_ancestor(
    hook, repo, capsys, tmp_path, monkeypatch
) -> None:
    proc = tmp_path / "proc"
    fake_proc(proc, {os.getpid(): (500, "gm"), 500: (400, "gm"), 400: (1, "pm")})
    monkeypatch.setattr(hook, "PROC_ROOT", proc)
    monkeypatch.setenv("COVEN_SESSION_ROLE", "gm")
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    assert hook.main() == 1
    assert "COVEN_SESSION_ROLE" in capsys.readouterr().err


def test_pre_commit_refuses_any_role_value_in_an_ancestor(
    hook, repo, capsys, tmp_path, monkeypatch
) -> None:
    proc = tmp_path / "proc"
    fake_proc(proc, {os.getpid(): (500, None), 500: (1, "x")})
    monkeypatch.setattr(hook, "PROC_ROOT", proc)
    repo.stage("user/note.md", "---\nname: n\ndescription: d\n---\n")
    assert hook.main() == 1
    assert "COVEN_SESSION_ROLE" in capsys.readouterr().err


def test_pm_session_walk_stops_on_loops_and_unreadable_processes(tmp_path: Path, hook) -> None:
    proc = tmp_path / "proc"
    fake_proc(proc, {10: (11, None), 11: (10, None)})
    assert not hook.has_session_role({}, proc, 10)
    assert not hook.has_session_role({}, proc, 999)
    assert hook.has_session_role({"COVEN_SESSION_ROLE": "pm"}, proc, 10)
    assert hook.has_session_role({"COVEN_SESSION_ROLE": ""}, proc, 10)


def test_pre_commit_scans_staged_approval_json_for_tokens(hook, repo, capsys) -> None:
    token = "ghp_" + "aB3d" * 9
    repo.stage("approvals/step-1.json", f'{{"id": "step-1", "note": "{token}"}}\n')
    assert hook.main() == 1
    err = capsys.readouterr().err
    assert "approvals/step-1.json:1" in err
    assert "GitHub token" in err
    assert token not in err


def test_pre_commit_allows_clean_approval_json_and_gives_approvals_no_index(hook, repo) -> None:
    repo.stage("approvals/step-1.json", '{"id": "step-1", "systems": ["orders-db"]}\n')
    assert hook.main() == 0
    assert not (repo.path / "approvals" / "INDEX.md").exists()


def test_pre_commit_indexes_systems_entries_but_not_guard_json(hook, repo) -> None:
    repo.stage("systems/orders-db.md", "---\nname: orders-db\ndescription: orders database\n---\n")
    repo.stage("systems/guard.json", "{}\n")
    assert hook.main() == 0
    assert (repo.path / "systems" / "INDEX.md").read_text() == entries.index_text(
        [entries.Entry("orders-db.md", "orders-db", "orders database")]
    )
    assert "systems/INDEX.md" in repo.git("diff", "--cached", "--name-only").split()
    assert "guard.json" not in (repo.path / "systems" / "INDEX.md").read_text()


def test_installed_hook_is_newer_than_the_two_that_ignored_non_pm_roles() -> None:
    from coven.memory import store

    assert (store.hook_version(HOOK.read_text()) or 0) >= 3


def test_staged_clean_entry_commits_although_the_worktree_now_holds_a_token(hook, repo) -> None:
    repo.stage("user/a.md", "---\nname: A\ndescription: clean\n---\n")
    (repo.path / "user" / "a.md").write_text("key " + "ghp_" + "aB3d" * 9 + "\n")
    assert hook.main() == 0
    assert "ghp_" not in repo.git("show", ":user/a.md")
    assert "- [A](a.md) — clean" in repo.git("show", ":user/INDEX.md")


def test_staged_token_is_refused_although_the_worktree_was_cleaned(hook, repo, capsys) -> None:
    token = "ghp_" + "aB3d" * 9
    repo.stage("user/a.md", f"---\nname: A\ndescription: d\n---\n{token}\n")
    (repo.path / "user" / "a.md").write_text("---\nname: A\ndescription: d\n---\nclean\n")
    assert hook.main() == 1
    assert "user/a.md" in capsys.readouterr().err


def test_index_uses_the_staged_description_not_the_worktree_one(hook, repo) -> None:
    repo.stage("user/a.md", "---\nname: A\ndescription: staged text\n---\n")
    (repo.path / "user" / "a.md").write_text("---\nname: A\ndescription: worktree text\n---\n")
    assert hook.main() == 0
    index = repo.git("show", ":user/INDEX.md")
    assert "staged text" in index
    assert "worktree text" not in index


def test_installed_hook_commits_what_is_staged_not_what_is_in_the_worktree(lab: Lab) -> None:
    store = lab.store()
    lab.write(store, "user/a.md", "A", "clean")
    lab.git(store, "add", "-A")
    (store / "user" / "a.md").write_text("key " + "ghp_" + "aB3d" * 9 + "\n")
    lab.git(store, "commit", "-q", "-m", "staged only")
    assert "ghp_" not in lab.git(store, "show", "HEAD:user/a.md")


def test_hook_on_an_old_python_prints_one_line_and_exits_1() -> None:
    code = (
        "import runpy, sys; sys.hexversion = 0x03090000; "
        f"runpy.run_path({str(HOOK)!r}, run_name='__main__')"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 1
    assert done.stderr == "coven memory hook needs Python 3.12+\n"


def test_index_regenerated(hook, repo) -> None:
    repo.stage("user/b.md", "---\nname: Beta\ndescription: second\n---\n")
    repo.stage("user/a.md", "---\nname: Alpha\ndescription: " + "w " * 100 + "\n---\n")
    repo.stage("projects/app/c.md", "---\nname: C\ndescription: third\n---\n")
    (repo.path / "user" / "unstaged.md").write_text("---\nname: Nope\ndescription: no\n---\n")
    assert hook.main() == 0
    user = (repo.path / "user" / "INDEX.md").read_text()
    assert user == entries.index_text(
        [entries.Entry("a.md", "Alpha", "w " * 100), entries.Entry("b.md", "Beta", "second")]
    )
    assert "Nope" not in user
    assert (repo.path / "projects/app/INDEX.md").read_text().endswith("- [C](c.md) — third\n")
    staged = repo.git("diff", "--cached", "--name-only").split()
    assert "user/INDEX.md" in staged
    assert "projects/app/INDEX.md" in staged


def test_index_regenerated_warns_about_an_entry_without_frontmatter(hook, repo, capsys) -> None:
    repo.stage("user/plain.md", "no frontmatter\n")
    assert hook.main() == 0
    assert "user/plain.md: no name/description frontmatter" in capsys.readouterr().err
    assert "- [plain.md](plain.md) — (no description)" in (repo.path / "user/INDEX.md").read_text()


def test_index_keeps_the_origin_line_byte_for_byte(hook, repo) -> None:
    line = "origin:\t https://example.com/team/app.git  "
    repo.stage("projects/app/INDEX.md", f"{entries.HEADER}\n{line}\n- [Old](old.md) — gone\n")
    repo.stage("projects/app/new.md", "---\nname: New\ndescription: fresh\n---\n")
    assert hook.main() == 0
    lines = (repo.path / "projects/app/INDEX.md").read_text().split("\n")
    assert lines[1] == line
    assert lines[2] == "- [New](new.md) — fresh"
    assert repo.git("show", ":projects/app/INDEX.md").split("\n")[1] == line


def test_index_with_an_origin_line_survives_losing_every_entry(hook, repo) -> None:
    repo.stage("projects/app/INDEX.md", f"{entries.HEADER}\n{ORIGIN}\n")
    repo.stage("projects/app/.gitkeep", "")
    assert hook.main() == 0
    assert (repo.path / "projects/app/INDEX.md").read_text() == entries.index_text([], ORIGIN)


def test_index_without_entries_or_origin_is_removed(hook, repo) -> None:
    repo.stage("user/a.md", "---\nname: A\ndescription: d\n---\n")
    assert hook.main() == 0
    repo.git("commit", "-q", "-m", "first")
    repo.git("rm", "-q", "user/a.md")
    assert hook.main() == 0
    assert not (repo.path / "user/INDEX.md").exists()
    assert "user/INDEX.md" not in repo.git("ls-files")


def test_pre_commit_fails_closed_on_any_error(hook, repo, monkeypatch) -> None:
    def boom() -> list[str]:
        raise RuntimeError("boom\nsecond line")

    monkeypatch.setattr(hook, "changed_paths", boom)
    with pytest.raises(SystemExit) as stop:
        hook.main()
    message = stop.value.code
    assert isinstance(message, str)
    assert "\n" not in message
    assert (
        message
        == "coven memory: pre-commit failed (RuntimeError: boom second line); commit refused"
    )


def test_pre_commit_fails_closed_outside_a_repo(tmp_path: Path) -> None:
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    done = subprocess.run(
        [sys.executable, "-I", str(HOOK)], cwd=plain, capture_output=True, text=True, check=False
    )
    assert done.returncode != 0
    assert done.stderr.startswith("coven memory: pre-commit failed (")
    assert len(done.stderr.splitlines()) == 1


def test_installed_hook_blocks_a_commit_with_a_token(lab: Lab) -> None:
    store = lab.store()
    lab.write(store, "user/a.md", "A", "d", body="key " + "ghp_" + "aB3d" * 9 + "\n")
    with pytest.raises(subprocess.CalledProcessError) as failed:
        lab.commit(store)
    assert "GitHub token" in failed.value.stderr
    assert "user/a.md" in failed.value.stderr


def test_installed_hook_writes_the_index_into_the_commit(lab: Lab) -> None:
    store = lab.store()
    lab.write(store, "user/a.md", "A", "first fact")
    lab.commit(store)
    assert "- [A](a.md) — first fact" in lab.git(store, "show", "HEAD:user/INDEX.md")
    assert lab.git(store, "status", "--porcelain") == ""


def test_index_that_is_a_symlink_is_not_written_through(hook, repo, tmp_path: Path) -> None:
    outside = tmp_path / "outside-index.md"
    outside.write_text("hand-written\n")
    (repo.path / "user").mkdir()
    (repo.path / "user" / "INDEX.md").symlink_to(outside)
    repo.git("add", "user/INDEX.md")
    repo.stage("user/a.md", "---\nname: Alpha\ndescription: first\n---\n")
    assert hook.main() == 0
    assert outside.read_text() == "hand-written\n"


# ---- the hook's git calls leave nothing behind ----------------------------------------------------

tools = test_proc.tools
open_stdin = test_proc.open_stdin


@pytest.mark.usefixtures("open_stdin")
def test_git_gets_dev_null_and_its_member_is_killed(
    hook: ModuleType, tools, tmp_path: Path
) -> None:
    tool = tools("git", "out")
    assert hook.git("status") == b"out"
    assert tool.stdin == "/dev/null"
    assert test_proc.wait_until_dead(tool.member)


def test_a_git_that_fails_raises_with_what_it_said_and_leaves_nothing(
    hook: ModuleType, tools
) -> None:
    tool = tools("git", "partial", exit_code=3)
    with pytest.raises(subprocess.CalledProcessError) as raised:
        hook.git("status")
    assert (raised.value.returncode, raised.value.output) == (3, b"partial")
    assert test_proc.wait_until_dead(tool.member)


def test_a_git_that_does_not_answer_times_out_and_leaves_nothing(
    hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "tools"
    folder.mkdir()
    (folder / "git").write_text(f"#!/bin/sh\nsleep 30 & echo $! > {tmp_path}/member\nwait\n")
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(hook, "GIT_TIMEOUT", 0.5)
    with pytest.raises(subprocess.TimeoutExpired):
        hook.git("status")
    assert test_proc.wait_until_dead(int((tmp_path / "member").read_text()))


# How long the member the fake git starts sleeps, holding git's stdout open.
MEMBER_SLEEP_SECONDS = 30


def fake_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> Path:
    """A `git` that runs `script`, first on PATH; its member's pid lands in `tmp_path/member`."""
    folder = tmp_path / "tools"
    folder.mkdir()
    (folder / "git").write_text(
        f"#!/bin/sh\nsleep {MEMBER_SLEEP_SECONDS} & echo $! > {tmp_path}/member\n{script}\n"
    )
    (folder / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return tmp_path / "member"


def test_a_member_that_holds_the_output_does_not_stall_the_read(
    hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the member keeps git's stdout open: a pipe read would wait for it, the temp file does not
    member = fake_git(tmp_path, monkeypatch, "echo hi")
    # Wall-clock, bounded by the hang this test sets up: git exits at once, so a read that waits
    # for the member to close the output (a pipe read to EOF) stalls until the member's sleep ends,
    # or until the hook's own GIT_TIMEOUT if that is shorter. Either takes at least this long. CPU
    # time cannot tell: it waits asleep.
    began = time.monotonic()
    assert hook.git("status") == b"hi\n"
    assert time.monotonic() - began < min(MEMBER_SLEEP_SECONDS, hook.GIT_TIMEOUT)
    assert test_proc.wait_until_dead(int(member.read_text()))


def test_an_interrupt_while_waiting_kills_the_group_then_propagates(
    hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    member = fake_git(tmp_path, monkeypatch, "wait")
    original = subprocess.Popen.wait
    seen: list[int] = []

    def interrupted(self: subprocess.Popen[bytes], timeout: float | None = None) -> int:
        if not seen:
            seen.append(self.pid)
            # the member's pid is written a moment after the start, and its file is empty before that
            deadline = time.monotonic() + 2.0
            while not (member.exists() and member.read_text()) and time.monotonic() < deadline:
                time.sleep(0.01)
            raise KeyboardInterrupt
        return original(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        hook.git("status")
    monkeypatch.undo()
    assert test_proc.wait_until_dead(int(member.read_text()))
