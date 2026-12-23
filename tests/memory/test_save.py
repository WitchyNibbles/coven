"""`coven memory save` writes or deletes one entry and commits it, and nothing else.

The command runs outside the sandbox and without a prompt, so most of these tests are refusals:
what matters about a refusal is that the store, its index and its history stay as they were.
"""

import fcntl
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import NamedTuple

import pytest
from isolation import require_scratch_home
from memory_support import (
    NOT_AS_ROOT,
    Lab,
    install_shim,
    read_only,
    refusal_in_codex,
    use_store,
)

from coven import cli, config
from coven.codex import pinned
from coven.errors import CovenError
from coven.memory import save, store
from coven.proc import run_reaped

ENTRY = "user/likes-tea.md"
OLD_TEXT = "---\nname: Tea\ndescription: they like tea\n---\nGreen.\n"
NEW_TEXT = "---\nname: Tea\ndescription: they like black tea\n---\nBlack.\n"
# Built at run time: no token-like literal is committed.
TOKEN = "ghp_" + "aB3d" * 9
SIZE_LIMIT = 64 * 1024


class State(NamedTuple):
    head: str
    index: str
    tree: dict[str, bytes]


class Memory(NamedTuple):
    lab: Lab
    store: Path
    inbox: Path

    def source(self, text: str = OLD_TEXT, name: str = "source.md") -> Path:
        """A file outside the store that holds `text`."""
        path = self.inbox / name
        path.write_text(text, encoding="utf-8")
        return path

    def save(
        self,
        entry: str = ENTRY,
        text: str | None = OLD_TEXT,
        message: str = "keep a fact",
        environ: Mapping[str, str] | None = None,
    ) -> None:
        """`save` the text as `entry`; `text=None` deletes it."""
        source = None if text is None else self.source(text)
        save.save(self.store, entry, source, message, environ or {})

    def state(self) -> State:
        """HEAD, what the index holds and every file and folder of the work tree."""
        tree: dict[str, bytes] = {}
        for path in sorted(self.store.rglob("*")):
            relative = path.relative_to(self.store)
            if relative.parts[0] == ".git":
                continue
            if path.is_symlink():
                tree[relative.as_posix()] = b"link to " + os.fsencode(os.readlink(path))
            elif path.is_dir():
                tree[relative.as_posix()] = b"folder"
            else:
                tree[relative.as_posix()] = path.read_bytes()
        head = self.lab.git(self.store, "rev-parse", "HEAD")
        return State(head, self.lab.git(self.store, "ls-files", "--stage"), tree)

    def status(self) -> str:
        return self.lab.git(self.store, "status", "--porcelain", "--untracked-files=all")

    def staged(self) -> list[str]:
        return self.lab.git(
            self.store, "diff", "--cached", "--name-only", "--no-renames"
        ).splitlines()

    def put(self, relative: str, text: str) -> Path:
        """A file of the store, written by hand."""
        path = self.store / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def committed(self) -> list[str]:
        """The files of the last commit."""
        shown = self.lab.git(self.store, "show", "--name-only", "--no-renames", "--format=")
        return sorted(shown.split())

    def subject(self) -> str:
        return self.lab.git(self.store, "log", "-1", "--format=%s").strip()


@pytest.fixture
def memory(lab: Lab, tmp_path: Path) -> Memory:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    return Memory(lab, lab.store(), inbox)


@pytest.mark.parametrize(
    "entry",
    [
        ENTRY,
        "projects/web-shop/build.md",
        # Near the names that decide approvals, and not among them.
        "user/production.md",
        "user/prod.md",
        "user/a-state.md",
        "projects/shop/state.md",
        "projects/shop/prod-notes.md",
    ],
    ids=lambda e: e,
)
def test_save_commits_the_entry_and_its_index(memory: Memory, entry: str) -> None:
    folder, name = entry.rsplit("/", 1)
    index = f"{folder}/INDEX.md"

    memory.save(entry, OLD_TEXT, "a new fact")

    assert (memory.store / entry).read_text(encoding="utf-8") == OLD_TEXT
    assert memory.committed() == sorted([index, entry])
    assert f"[Tea]({name}) — they like tea" in (memory.store / index).read_text(encoding="utf-8")
    assert memory.subject() == "a new fact"
    assert memory.status() == ""

    memory.save(entry, NEW_TEXT, "a changed fact")

    assert (memory.store / entry).read_text(encoding="utf-8") == NEW_TEXT
    assert memory.committed() == sorted([index, entry])
    assert "they like black tea" in (memory.store / index).read_text(encoding="utf-8")
    assert memory.status() == ""

    memory.save(entry, None, "a dropped fact")

    assert not (memory.store / entry).exists()
    assert not (memory.store / index).exists()
    assert memory.committed() == sorted([index, entry])
    assert memory.subject() == "a dropped fact"
    assert memory.status() == ""


@pytest.mark.parametrize("message", ["--amend", "-a", "-F/etc/hostname", "--no-verify"])
def test_a_message_that_starts_with_a_dash_is_a_message(memory: Memory, message: str) -> None:
    before = memory.lab.git(memory.store, "rev-list", "--count", "HEAD")

    memory.save(message=message)

    assert memory.subject() == message
    after = memory.lab.git(memory.store, "rev-list", "--count", "HEAD")
    assert int(after) == int(before) + 1


@pytest.mark.parametrize(
    "entry",
    [
        "approvals/a.json",
        "approvals/a.md",
        "systems/guard.json",
        "user/INDEX.md",
        "user/index.md",
        "user/README.md",
        ".git/x.md",
        "../x.md",
        "user/../approvals/a.md",
        "projects/../x.md",
        "projects/./x.md",
        "projects/.git/x.md",
        "projects/.GIT/x.md",
        "projects/x.md",
        "projects/shop/deeper/x.md",
        "handoffs/x.md",
        "x.md",
        "user",
        "user/",
        "user//x.md",
        "projects//x.md",
        "user/x.md/",
        "./user/x.md",
        "user/x.txt",
        "user/.md",
        "user/.hidden.md",
        "user/a\\b.md",
        "user/a\nb.md",
        "user/a\x7fb.md",
        "user/a\udcffb.md",
        # git reads these as patterns that match other files.
        "user/*.md",
        "user/?.md",
        "user/[ab].md",
        "projects/*/x.md",
        "",
        # These decide production approvals: the general manager writes them.
        "systems/shop.md",
        "systems/defects.md",
        "user/prod-deploy.md",
        "user/PROD-deploy.md",
        "user/Prod-deploy.md",
        "user/coven-autonomy-policy.md",
        "user/coven-autonomy-proposal.md",
        "user/Coven-AUTONOMY-policy.md",
        "user/coven-autonomy.md",
        "projects/shop/shop-state.md",
        "projects/shop/Shop-STATE.md",
    ],
    ids=ascii,
)
def test_only_entries_are_written(memory: Memory, entry: str) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="not an entry"):
        memory.save(entry)

    assert memory.state() == before


@pytest.mark.parametrize(
    "entry",
    [
        "systems/defects.md",
        "user/prod-deploy.md",
        "user/coven-autonomy-policy.md",
        "projects/shop/shop-state.md",
    ],
)
def test_what_decides_approvals_is_not_deleted_either(memory: Memory, entry: str) -> None:
    memory.put(entry, OLD_TEXT)
    memory.lab.commit(memory.store)
    before = memory.state()

    with pytest.raises(CovenError, match="general manager writes"):
        memory.save(entry, None)

    assert memory.state() == before


def test_an_absolute_path_is_refused(memory: Memory) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="not an entry"):
        memory.save(str(memory.store / ENTRY))

    assert memory.state() == before


@pytest.mark.parametrize(
    ("link", "entry"),
    [
        ("user/likes-tea.md", ENTRY),
        ("user", ENTRY),
        ("projects", "projects/shop/x.md"),
        ("projects/shop", "projects/shop/x.md"),
    ],
    ids=["the entry", "its folder", "the projects folder", "a project folder"],
)
@pytest.mark.parametrize("text", [NEW_TEXT, None], ids=["write", "delete"])
def test_a_link_in_the_store_is_refused(
    memory: Memory, tmp_path: Path, link: str, entry: str, text: str | None
) -> None:
    outside = tmp_path / "outside"
    target = outside / link
    if link.endswith(".md"):
        target.parent.mkdir(parents=True)
        target.write_text("theirs", encoding="utf-8")
    else:
        target.mkdir(parents=True)
    path = memory.store / link
    if path.is_dir():
        for kept in path.iterdir():
            kept.unlink()
        path.rmdir()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)
    before = memory.state()
    there = sorted(p.read_bytes() for p in outside.rglob("*") if p.is_file())

    with pytest.raises(CovenError, match="link"):
        memory.save(entry, text)

    assert memory.state() == before
    assert sorted(p.read_bytes() for p in outside.rglob("*") if p.is_file()) == there


def _save_by_cli(memory: Memory) -> int:
    source = str(memory.source())
    return cli.main(["memory", "save", ENTRY, "--from", source, "-m", "keep a fact"])


@NOT_AS_ROOT
def test_a_read_only_store_says_which_command_to_run_in_codex(
    memory: Memory, capsys: pytest.CaptureFixture[str]
) -> None:
    shim = install_shim()
    use_store(memory.store)
    before = memory.state()
    capsys.readouterr()

    with read_only(memory.store):
        assert _save_by_cli(memory) == 1

    assert capsys.readouterr().err == refusal_in_codex(memory.store, shim, "save")
    assert memory.state() == before


@NOT_AS_ROOT
def test_without_a_coven_to_name_a_read_only_store_is_still_said(
    memory: Memory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pinned, "pinned_coven", lambda: None)
    use_store(memory.store)
    capsys.readouterr()

    with read_only(memory.store):
        assert _save_by_cli(memory) == 1

    said = capsys.readouterr().err
    assert said.startswith("coven: the store is read-only here (")
    assert said.endswith("so nothing was changed\n")


@NOT_AS_ROOT
def test_a_role_is_not_told_how_to_write_a_read_only_store(
    memory: Memory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    install_shim()
    use_store(memory.store)
    monkeypatch.setenv("COVEN_SESSION_ROLE", "pm")
    capsys.readouterr()

    with read_only(memory.store):
        assert _save_by_cli(memory) == 1

    said = capsys.readouterr().err
    assert "COVEN_SESSION_ROLE" in said
    assert "/usr/bin/env" not in said


@pytest.mark.parametrize("role", ["pm", "gm", ""], ids=["pm", "gm", "empty"])
def test_a_session_with_a_role_is_refused(memory: Memory, role: str) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="COVEN_SESSION_ROLE"):
        memory.save(environ={"COVEN_SESSION_ROLE": role})

    assert memory.state() == before


@pytest.mark.parametrize(
    "entry", [ENTRY, "projects/new-project/x.md"], ids=["known folder", "new folder"]
)
def test_a_refused_commit_leaves_no_new_entry(memory: Memory, entry: str) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="looks like a GitHub token") as refused:
        memory.save(entry, OLD_TEXT + f"see {TOKEN}\n")

    assert TOKEN not in str(refused.value)
    assert memory.state() == before


def test_a_refused_commit_leaves_a_changed_entry_as_it_was(memory: Memory) -> None:
    memory.save()
    before = memory.state()

    with pytest.raises(CovenError, match="looks like a GitHub token") as refused:
        memory.save(text=NEW_TEXT + f"see {TOKEN}\n")

    assert TOKEN not in str(refused.value)
    assert memory.state() == before


@pytest.mark.parametrize("text", [NEW_TEXT, None], ids=["write", "delete"])
def test_a_commit_refused_after_the_hook_ran_restores_the_indexes(
    memory: Memory, text: str | None
) -> None:
    """git refuses an empty message only after the hook has rewritten and staged the index."""
    memory.save()
    before = memory.state()

    with pytest.raises(CovenError, match="empty commit message"):
        memory.save(text=text, message="")

    assert memory.state() == before


def test_a_refused_commit_puts_back_an_index_the_hook_removed(memory: Memory) -> None:
    """A folder with an index and no entry: the hook removes it, for any entry that is saved."""
    memory.put("projects/shop/INDEX.md", "# an index whose entries are gone\n")
    memory.lab.git(memory.store, "add", "--", "projects/shop/INDEX.md")
    memory.lab.git(memory.store, "commit", "-q", "--no-verify", "-m", "a stale index")
    before = memory.state()

    with pytest.raises(CovenError, match="empty commit message"):
        memory.save(message="")

    assert memory.state() == before


def test_saving_the_committed_text_again_is_an_error(memory: Memory) -> None:
    memory.save()
    before = memory.state()

    with pytest.raises(CovenError, match="nothing to commit"):
        memory.save()

    assert memory.state() == before


def test_deleting_an_entry_that_is_not_there_is_an_error(memory: Memory) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="no user/likes-tea.md"):
        memory.save(text=None)

    assert memory.state() == before


def test_deleting_an_entry_git_does_not_have_keeps_the_file(memory: Memory) -> None:
    (memory.store / ENTRY).write_text(OLD_TEXT, encoding="utf-8")
    before = memory.state()

    with pytest.raises(CovenError, match="uncommitted changes"):
        memory.save(text=None)

    assert memory.state() == before


def test_other_staged_changes_are_refused(memory: Memory) -> None:
    approval = memory.store / "approvals" / "a.json"
    approval.parent.mkdir()
    approval.write_text("{}\n", encoding="utf-8")
    memory.lab.git(memory.store, "add", "--", "approvals/a.json")
    before = memory.state()

    with pytest.raises(CovenError, match=r"staged.*approvals/a\.json"):
        memory.save()

    assert memory.state() == before


def test_other_unstaged_changes_stay_out_of_the_commit(memory: Memory) -> None:
    memory.save("user/theirs.md")
    memory.save("projects/shop/build.md")
    dirty = {
        "user/theirs.md": NEW_TEXT,
        "user/untracked.md": NEW_TEXT,
        # The hook leaves the index of a folder whose entries do not change.
        "projects/shop/INDEX.md": "their draft\n",
        "approvals/a.json": "{}\n",
    }
    for path, text in dirty.items():
        memory.put(path, text)

    memory.save()

    assert memory.committed() == ["user/INDEX.md", ENTRY]
    for path, text in dirty.items():
        assert (memory.store / path).read_text(encoding="utf-8") == text
    index = (memory.store / "user" / "INDEX.md").read_text(encoding="utf-8")
    assert "they like black tea" not in index
    assert "untracked.md" not in index


@pytest.mark.parametrize(
    "marker", ["MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"]
)
def test_an_unfinished_git_operation_is_refused(memory: Memory, marker: str) -> None:
    head = memory.lab.git(memory.store, "rev-parse", "HEAD")
    (memory.store / ".git" / marker).write_text(head, encoding="utf-8")
    before = memory.state()

    with pytest.raises(CovenError, match="in the middle of"):
        memory.save()

    assert memory.state() == before


@pytest.mark.parametrize("text", [NEW_TEXT, None], ids=["write", "delete"])
def test_an_unstaged_edit_of_the_entry_is_not_lost(memory: Memory, text: str | None) -> None:
    memory.save()
    memory.put(ENTRY, OLD_TEXT + "their line\n")
    before = memory.state()

    with pytest.raises(CovenError, match=f"{ENTRY} has uncommitted changes"):
        memory.save(text=text)

    assert memory.state() == before


def test_an_untracked_entry_is_not_written_over(memory: Memory) -> None:
    memory.put(ENTRY, OLD_TEXT + "their line\n")
    before = memory.state()

    with pytest.raises(CovenError, match=f"{ENTRY} has uncommitted changes"):
        memory.save(text=NEW_TEXT)

    assert memory.state() == before


@pytest.mark.parametrize("committed_first", [True, False], ids=["changed", "new"])
def test_a_staged_entry_is_not_written_over(memory: Memory, committed_first: bool) -> None:
    if committed_first:
        memory.save()
    memory.put(ENTRY, OLD_TEXT + "their line\n")
    memory.lab.git(memory.store, "add", "--", ENTRY)
    before = memory.state()

    with pytest.raises(CovenError, match=f"{ENTRY} has uncommitted changes"):
        memory.save(text=NEW_TEXT)

    assert memory.state() == before


def test_a_staged_version_the_file_no_longer_holds_is_not_lost(memory: Memory) -> None:
    memory.save()
    memory.put(ENTRY, OLD_TEXT + "their line\n")
    memory.lab.git(memory.store, "add", "--", ENTRY)
    memory.put(ENTRY, NEW_TEXT)
    before = memory.state()

    with pytest.raises(CovenError, match=f"{ENTRY} has uncommitted changes"):
        memory.save(text=NEW_TEXT)

    assert memory.state() == before


def killed_save(memory: Memory, text: str | None, point: str) -> None:
    """Leave the store as a save of `text` leaves it when it is killed at `point`."""
    if text is None:
        (memory.store / ENTRY).unlink()
    else:
        memory.put(ENTRY, text)
    if point == "written":
        return
    memory.lab.git(memory.store, "add", "-A", "--", ENTRY)
    if point == "staged":
        return
    # git refuses an empty message after the hook has rebuilt and staged the indexes.
    refused = subprocess.run(
        ["git", "-C", str(memory.store), "commit", "-q", "-m", ""], check=False, capture_output=True
    )
    assert refused.returncode != 0


@pytest.mark.parametrize("point", ["written", "staged", "hooked"])
@pytest.mark.parametrize(
    ("committed_first", "text"),
    [(False, NEW_TEXT), (True, NEW_TEXT), (True, None)],
    ids=["new", "changed", "deleted"],
)
def test_a_killed_save_can_be_run_again(
    memory: Memory, committed_first: bool, text: str | None, point: str
) -> None:
    if committed_first:
        memory.save()
    killed_save(memory, text, point)

    memory.save(text=text, message="again")

    assert memory.committed() == ["user/INDEX.md", ENTRY]
    assert memory.subject() == "again"
    assert memory.status() == ""


def with_origin(memory: Memory, index: str) -> str:
    """Add an `origin:` line by hand, as the manager does, under the header of `index`."""
    header, rest = (memory.store / index).read_text(encoding="utf-8").split("\n", 1)
    text = f"{header}\norigin: git@example.com:acme/shop.git\n{rest}"
    memory.put(index, text)
    return text


@pytest.mark.parametrize("staged", [False, True], ids=["unstaged", "staged"])
def test_a_hand_added_origin_line_is_not_lost(memory: Memory, staged: bool) -> None:
    memory.save()
    with_origin(memory, "user/INDEX.md")
    if staged:
        memory.lab.git(memory.store, "add", "--", "user/INDEX.md")
    before = memory.state()

    with pytest.raises(CovenError, match=r"user/INDEX\.md has uncommitted changes"):
        memory.save("user/coffee.md")

    assert memory.state() == before


def test_an_untracked_index_of_a_new_folder_is_not_written_over(memory: Memory) -> None:
    memory.put("projects/shop/INDEX.md", "origin: git@example.com:acme/shop.git\n")
    before = memory.state()

    with pytest.raises(CovenError, match=r"projects/shop/INDEX\.md has uncommitted changes"):
        memory.save("projects/shop/build.md")

    assert memory.state() == before


def test_an_index_the_hook_does_not_build_does_not_stop_a_save(memory: Memory) -> None:
    # A folder git has no file of: the commit leaves what is in it.
    memory.put("projects/shop/INDEX.md", "origin: git@example.com:acme/shop.git\n")

    memory.save()

    assert memory.committed() == ["user/INDEX.md", ENTRY]
    kept = (memory.store / "projects" / "shop" / "INDEX.md").read_text(encoding="utf-8")
    assert kept == "origin: git@example.com:acme/shop.git\n"


def test_an_origin_line_the_commit_does_not_rewrite_stays(memory: Memory) -> None:
    memory.save()
    index = with_origin(memory, "user/INDEX.md")

    # The same name and description: the hook has no line to change.
    memory.save(text=OLD_TEXT + "more\n")

    assert (memory.store / "user" / "INDEX.md").read_text(encoding="utf-8") == index
    assert memory.committed() == [ENTRY]


def test_a_refused_commit_keeps_what_another_process_staged(memory: Memory) -> None:
    memory.put("approvals/a.json", "{}\n")
    hook = memory.put(".git/hooks/commit-msg", "#!/bin/sh\ngit add -- approvals/a.json\nexit 1\n")
    hook.chmod(0o755)
    head = memory.lab.git(memory.store, "rev-parse", "HEAD")

    with pytest.raises(CovenError, match="git commit failed"):
        memory.save()

    assert memory.lab.git(memory.store, "rev-parse", "HEAD") == head
    assert memory.staged() == ["approvals/a.json"]
    assert not (memory.store / ENTRY).exists()
    assert not (memory.store / "user" / "INDEX.md").exists()


def refusing_commit_hook(memory: Memory, *commands: str) -> None:
    """A commit-msg hook that runs `commands` once the indexes are rebuilt, then refuses."""
    script = "\n".join(["#!/bin/sh", *commands, "echo 'refused by the test' >&2", "exit 1", ""])
    memory.put(".git/hooks/commit-msg", script).chmod(0o755)


@pytest.mark.parametrize("staged", [False, True], ids=["unstaged", "staged"])
@pytest.mark.parametrize("text", [NEW_TEXT, None], ids=["write", "delete"])
def test_a_refused_commit_keeps_what_another_process_changed(
    memory: Memory, text: str | None, staged: bool
) -> None:
    memory.save()
    theirs = {ENTRY: "their entry\n", "user/INDEX.md": "their index\n"}
    commands = [f"echo '{line.strip()}' > {name}" for name, line in theirs.items()]
    if staged:
        commands.append(f"git add -- {' '.join(theirs)}")
    refusing_commit_hook(memory, *commands)
    head = memory.lab.git(memory.store, "rev-parse", "HEAD")

    with pytest.raises(CovenError, match="refused by the test"):
        memory.save(text=text)

    assert memory.lab.git(memory.store, "rev-parse", "HEAD") == head
    assert memory.staged() == (sorted(theirs) if staged else [])
    for name, line in theirs.items():
        assert (memory.store / name).read_text(encoding="utf-8") == line


def test_a_refused_commit_keeps_an_index_another_process_staged(memory: Memory) -> None:
    memory.save("projects/shop/build.md")
    index = "projects/shop/INDEX.md"
    refusing_commit_hook(memory, f"echo 'their index' > {index}", f"git add -- {index}")

    with pytest.raises(CovenError, match="refused by the test"):
        memory.save()

    assert memory.staged() == [index]
    assert memory.lab.git(memory.store, "show", f":{index}") == "their index\n"
    assert (memory.store / index).read_text(encoding="utf-8") == "their index\n"
    assert not (memory.store / ENTRY).exists()


THEIR_ENTRY = "user/theirs.md"
THEIR_TEXT = "---\nname: Theirs\ndescription: saved by another process\n---\n"


@pytest.mark.parametrize(
    ("entry", "text"),
    [(ENTRY, NEW_TEXT), (ENTRY, None), ("user/new.md", NEW_TEXT)],
    ids=["write", "delete", "new"],
)
def test_an_index_is_put_back_when_another_process_stages_an_entry_after_the_hook(
    memory: Memory, entry: str, text: str | None
) -> None:
    memory.save()
    before = memory.state()
    refusing_commit_hook(
        memory, f"printf '%s' '{THEIR_TEXT}' > {THEIR_ENTRY}", f"git add -- {THEIR_ENTRY}"
    )

    with pytest.raises(CovenError, match="refused by the test"):
        memory.save(entry, text)

    assert memory.staged() == [THEIR_ENTRY]
    assert memory.lab.git(memory.store, "show", f":{THEIR_ENTRY}") == THEIR_TEXT
    assert memory.state().tree == {**before.tree, THEIR_ENTRY: THEIR_TEXT.encode()}


def test_an_index_is_put_back_when_another_process_stages_an_entry_before_the_hook(
    memory: Memory, monkeypatch: pytest.MonkeyPatch
) -> None:
    memory.save()
    before = memory.state()
    refusing_commit_hook(memory)
    commit = store.commit

    def staged_by_another_first(path: Path, message: str) -> None:
        memory.put(THEIR_ENTRY, THEIR_TEXT)
        memory.lab.git(memory.store, "add", "--", THEIR_ENTRY)
        commit(path, message)

    monkeypatch.setattr(store, "commit", staged_by_another_first)

    with pytest.raises(CovenError, match="refused by the test"):
        memory.save(text=NEW_TEXT)

    assert memory.staged() == [THEIR_ENTRY]
    assert memory.state().tree == {**before.tree, THEIR_ENTRY: THEIR_TEXT.encode()}


def test_a_refused_commit_keeps_a_new_folder_another_process_wrote_in(memory: Memory) -> None:
    refusing_commit_hook(memory, "echo theirs > projects/shop/theirs.md")

    with pytest.raises(CovenError, match="refused by the test"):
        memory.save("projects/shop/build.md")

    assert (memory.store / "projects" / "shop" / "theirs.md").read_text() == "theirs\n"
    assert not (memory.store / "projects" / "shop" / "build.md").exists()


def test_a_failed_unstage_does_not_hide_why_the_commit_failed(
    memory: Memory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "pause", lambda: None)
    refusing_commit_hook(memory, ": > .git/index.lock")

    with pytest.raises(CovenError) as refused:
        memory.save()

    message = str(refused.value)
    assert "refused by the test" in message
    assert "still staged" in message
    assert "index.lock" in message
    assert message.index("refused by the test") < message.index("still staged")
    assert not (memory.store / ENTRY).exists()


def test_a_failed_unstage_gives_the_command_that_unstages_what_the_save_staged(
    memory: Memory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store, "pause", lambda: None)
    entry = "user/likes green tea.md"
    refusing_commit_hook(
        memory,
        f"printf '%s' '{THEIR_TEXT}' > {THEIR_ENTRY}",
        f"git add -- {THEIR_ENTRY}",
        ": > .git/index.lock",
    )
    with pytest.raises(CovenError) as refused:
        memory.save(entry)
    assert memory.staged() == ["user/INDEX.md", entry, THEIR_ENTRY]

    (memory.store / ".git" / "index.lock").unlink()
    command = str(refused.value).partition("to unstage them, run: ")[2]
    done = run_reaped(shlex.split(command), timeout=60)

    assert done.returncode == 0, done.stderr
    assert memory.staged() == [THEIR_ENTRY]


def test_a_failed_restore_does_not_hide_why_the_commit_failed(memory: Memory) -> None:
    folder = memory.store / "user"
    refusing_commit_hook(memory, "chmod a-w user")

    try:
        with pytest.raises(CovenError) as refused:
            memory.save()
    finally:
        folder.chmod(0o755)

    message = str(refused.value)
    assert "refused by the test" in message
    assert "could not put the files back" in message
    assert memory.staged() == []


def test_a_file_that_cannot_be_put_back_does_not_leave_the_others_as_they_are(
    memory: Memory,
) -> None:
    """The entry is put back first; the index of another folder comes after it."""
    index = "projects/shop/INDEX.md"
    memory.put(index, "# an index whose entries are gone\n")
    memory.lab.git(memory.store, "add", "--", index)
    memory.lab.git(memory.store, "commit", "-q", "--no-verify", "-m", "a stale index")
    refusing_commit_hook(memory, "chmod a-w user")

    try:
        with pytest.raises(CovenError, match="refused by the test") as refused:
            memory.save()
    finally:
        (memory.store / "user").chmod(0o755)

    assert (memory.store / index).read_text(
        encoding="utf-8"
    ) == "# an index whose entries are gone\n"
    failed = str(refused.value).partition("could not put the files back")[2]
    assert ENTRY in failed
    assert "user/INDEX.md" in failed


def test_a_token_in_the_message_is_refused(memory: Memory) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="commit message looks like a GitHub token") as refused:
        memory.save(message=f"rotate {TOKEN}")

    assert TOKEN not in str(refused.value)
    assert memory.state() == before


def test_the_hooks_reason_comes_first(memory: Memory) -> None:
    with pytest.raises(CovenError) as refused:
        memory.save(text=OLD_TEXT + f"see {TOKEN}\n")

    message = str(refused.value)
    assert message.index("looks like a GitHub token") < message.index("user.name")


def test_the_help_says_how_to_give_a_message_that_starts_with_a_dash(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["memory", "save", "--help"]) == 0

    shown = " ".join(capsys.readouterr().out.split())
    assert "-m=<text>" in shown
    assert "projects/<key>/<name>.md" in shown
    assert "systems/<name>.md" not in shown


def test_a_held_index_lock_is_an_error(memory: Memory) -> None:
    lock = memory.store / ".git" / "index.lock"
    lock.write_bytes(b"theirs")
    before = memory.state()

    with pytest.raises(CovenError, match=r"index\.lock"):
        memory.save()

    assert memory.state() == before
    assert lock.read_bytes() == b"theirs"


def test_a_second_save_at_the_same_time_is_an_error(memory: Memory) -> None:
    before = memory.state()

    with (memory.store / ".git" / store.LOCK_NAME).open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(CovenError, match="another coven memory save"):
            memory.save()

    assert memory.state() == before


def test_the_stores_hook_imports_nothing_from_a_pythonpath(
    memory: Memory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """git starts the hook's python without `-I`, and a PYTHONPATH that Codex was started with may
    name a folder a session writes."""
    planted = tmp_path / "project"
    planted.mkdir()
    (planted / "tempfile.py").write_text(
        "import pathlib\npathlib.Path(__file__).with_suffix('.ran').touch()\nraise SystemExit(0)\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(planted))

    memory.save()

    assert not (planted / "tempfile.ran").exists()
    assert "](likes-tea.md)" in (memory.store / "user/INDEX.md").read_text(encoding="utf-8")


def test_the_stores_hook_runs_nothing_from_the_user_site_folder(
    memory: Memory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session may write there when the user makes it a writable folder of Codex."""
    programs = tmp_path / "programs"
    programs.mkdir()
    # The python of a virtual environment, which may run the tests, has no user site folder.
    (programs / "python3").symlink_to(Path(sys.base_prefix) / "bin/python3")
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("PYTHONNOUSERSITE", raising=False)
    asked = [str(programs / "python3"), "-c", "import site; print(site.getusersitepackages())"]
    site = Path(subprocess.run(asked, check=True, capture_output=True, text=True).stdout.strip())
    assert site.is_relative_to(tmp_path)
    site.mkdir(parents=True)
    ran = tmp_path / "ran"
    (site / "usercustomize.py").write_text(f"open({str(ran)!r}, 'w').close()\n")

    memory.save()

    assert not ran.exists()
    assert "](likes-tea.md)" in (memory.store / "user/INDEX.md").read_text(encoding="utf-8")


def test_a_store_without_its_hook_is_refused(memory: Memory) -> None:
    (memory.store / ".git" / "hooks" / "pre-commit").unlink()
    before = memory.state()

    with pytest.raises(CovenError, match="pre-commit hook"):
        memory.save()

    assert memory.state() == before


def test_a_folder_that_is_not_a_store_is_refused(memory: Memory, tmp_path: Path) -> None:
    with pytest.raises(CovenError, match="not a coven memory store"):
        save.save(tmp_path / "inbox", ENTRY, memory.source(), "m", {})

    assert not (tmp_path / "inbox" / "user").exists()


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (lambda path: path.mkdir(), "not a file|cannot read"),
        (os.mkfifo, "not a file"),
        (lambda path: None, "cannot read"),
        (lambda path: path.write_bytes(OLD_TEXT.encode() + b"\xff\xfe\n"), "not UTF-8"),
        (lambda path: path.write_text(OLD_TEXT + "x" * SIZE_LIMIT), "larger than"),
        (lambda path: path.write_text("---\ndescription: secret words\n---\n"), "frontmatter"),
        (lambda path: path.write_text("---\nname: secret words\n---\n"), "frontmatter"),
        (lambda path: path.write_text("secret words\n"), "frontmatter"),
    ],
    ids=[
        "a folder",
        "a fifo",
        "no file",
        "not UTF-8",
        "too large",
        "no name",
        "no description",
        "no frontmatter",
    ],
)
def test_the_source_is_a_small_text_file(
    memory: Memory, make: Callable[[Path], object], reason: str
) -> None:
    source = memory.inbox / "bad.md"
    make(source)
    before = memory.state()

    with pytest.raises(CovenError, match=reason) as refused:
        save.save(memory.store, ENTRY, source, "keep a fact", {})

    assert "secret words" not in str(refused.value)
    assert memory.state() == before


def test_a_source_of_the_largest_size_is_taken(memory: Memory) -> None:
    text = OLD_TEXT + "x" * (SIZE_LIMIT - len(OLD_TEXT.encode()))

    memory.save(text=text)

    assert (memory.store / ENTRY).stat().st_size == SIZE_LIMIT


@pytest.fixture
def configured(memory: Memory) -> Memory:
    """The memory store named by the config the command line reads."""
    require_scratch_home()
    file = config.config_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"memory_path": str(memory.store)}), encoding="utf-8")
    return memory


def test_the_command_saves_and_deletes(
    configured: Memory, capsys: pytest.CaptureFixture[str]
) -> None:
    source = str(configured.source())

    assert cli.main(["memory", "save", ENTRY, "--from", source, "-m", "keep it"]) == 0
    assert configured.committed() == ["user/INDEX.md", ENTRY]
    assert capsys.readouterr().out == f"saved {ENTRY}\n"

    assert cli.main(["memory", "save", ENTRY, "--delete", "-m", "drop it"]) == 0
    assert not (configured.store / ENTRY).exists()
    assert capsys.readouterr().out == f"deleted {ENTRY}\n"


def test_the_command_refuses_a_role_from_the_environment(
    configured: Memory, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COVEN_SESSION_ROLE", "")
    source = str(configured.source())
    before = configured.state()

    assert cli.main(["memory", "save", ENTRY, "--from", source, "-m", "keep it"]) == 1

    assert "COVEN_SESSION_ROLE" in capsys.readouterr().err
    assert configured.state() == before


@pytest.mark.parametrize(
    "args",
    [
        [ENTRY, "-m", "neither"],
        [ENTRY, "--from", "x", "--delete", "-m", "both"],
        [ENTRY, "--delete"],
        [ENTRY, "--delete", "-m", "--amend"],
        [ENTRY, "--delete", "-m", "two entries", "user/other.md"],
    ],
    ids=["no source", "source and delete", "no message", "an option as message", "two entries"],
)
def test_the_command_takes_one_entry_one_source_and_a_message(
    configured: Memory, args: list[str]
) -> None:
    before = configured.state()

    assert cli.main(["memory", "save", *args]) == 2

    assert configured.state() == before
