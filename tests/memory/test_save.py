"""`coven memory save` writes or deletes one entry and commits it, and nothing else.

The command runs outside the sandbox and without a prompt, so most of these tests are refusals:
what matters about a refusal is that the store, its index and its history stay as they were.
"""

import fcntl
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

import pytest
from isolation import require_scratch_home
from memory_support import Lab

from coven import cli, config
from coven.errors import CovenError
from coven.memory import save

ENTRY = "user/likes-tea.md"
OLD_TEXT = "---\nname: Tea\ndescription: they like tea\n---\nGreen.\n"
NEW_TEXT = "---\nname: Tea\ndescription: they like black tea\n---\nBlack.\n"
# Built at run time: no token-like literal is committed.
TOKEN = "ghp_" + "aB3d" * 9
SIZE_LIMIT = 64 * 1024


class State(NamedTuple):
    head: str
    index: bytes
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
        """HEAD, the index's bytes and every file and folder of the work tree."""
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
        return State(head, (self.store / ".git" / "index").read_bytes(), tree)

    def status(self) -> str:
        return self.lab.git(self.store, "status", "--porcelain", "--untracked-files=all")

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
    "entry", [ENTRY, "systems/shop.md", "projects/web-shop/build.md"], ids=lambda e: e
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
    ],
    ids=ascii,
)
def test_only_entries_are_written(memory: Memory, entry: str) -> None:
    before = memory.state()

    with pytest.raises(CovenError, match="not an entry"):
        memory.save(entry)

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

    with pytest.raises(CovenError, match="git add failed"):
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
    memory.save("systems/shop.md")
    dirty = {
        "user/theirs.md": NEW_TEXT,
        "user/untracked.md": NEW_TEXT,
        "systems/INDEX.md": "their draft\n",
        "approvals/a.json": "{}\n",
    }
    (memory.store / "approvals").mkdir()
    for path, text in dirty.items():
        (memory.store / path).write_text(text, encoding="utf-8")

    memory.save()

    assert memory.committed() == ["user/INDEX.md", ENTRY]
    for path, text in dirty.items():
        assert (memory.store / path).read_text(encoding="utf-8") == text
    index = (memory.store / "user" / "INDEX.md").read_text(encoding="utf-8")
    assert "they like black tea" not in index
    assert "untracked.md" not in index


def test_a_merge_in_progress_is_refused(memory: Memory) -> None:
    head = memory.lab.git(memory.store, "rev-parse", "HEAD")
    (memory.store / ".git" / "MERGE_HEAD").write_text(head, encoding="utf-8")
    before = memory.state()

    with pytest.raises(CovenError, match="merge or rebase"):
        memory.save()

    assert memory.state() == before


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

    with (memory.store / ".git" / save.LOCK_NAME).open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(CovenError, match="another coven memory save"):
            memory.save()

    assert memory.state() == before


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
def test_the_source_is_a_small_text_file(memory: Memory, make, reason: str) -> None:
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
