"""`coven memory search`: the entries that hold the words, best first, with line numbers.

Every store and project here is invented and lives under the test's scratch HOME.
"""

import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest
from isolation import require_scratch_home
from memory_support import Lab
from support import REPO, commit_all, git

from coven import cli, config, memory
from coven.errors import CovenError
from coven.memory import keys, search

LAUNCHER = REPO / "bin" / "coven"
HOOKS = REPO / "hooks"
PROJECT = "work"
SCOPE = f"searched user/, systems/ and projects/{PROJECT}/; --all adds the other projects"
SCOPE_ALL = "searched user/, systems/ and all projects"
LONG_RUN = 500
PROCESS_TIMEOUT = 60


class Ran(NamedTuple):
    code: int
    out: str
    err: str

    @property
    def lines(self) -> list[str]:
        return self.out.splitlines()


class Shop(NamedTuple):
    lab: Lab
    store: Path
    folder: Path

    def write(self, relative: str, description: str, *body: str, name: str | None = None) -> Path:
        """An entry; its body lines start at line 7 of the file."""
        text = "\n".join(body) + "\n" if body else "Body.\n"
        stem = Path(relative).stem
        self.lab.write(self.store, relative, name or stem, description, text)
        return self.store / relative

    def link_folder(self, relative: str, target: Path) -> None:
        """A symlink to `target` in place of the folder of the store at `relative`."""
        link = self.store / relative
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_dir():
            shutil.rmtree(link)
        link.symlink_to(target, target_is_directory=True)

    def run(self, capsys: pytest.CaptureFixture[str], *args: str) -> Ran:
        capsys.readouterr()
        code = cli.main(["memory", "search", *args])
        captured = capsys.readouterr()
        return Ran(code, captured.out, captured.err)


def point_config_at(store: Path) -> None:
    require_scratch_home()
    file = config.config_file()
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"memory_path": str(store)}))


@pytest.fixture
def shop(lab: Lab, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Shop:
    """A store, a config that names it and a working folder whose project key is `work`."""
    store = lab.store("memory")
    point_config_at(store)
    folder = tmp_path / "projects-here" / PROJECT
    folder.mkdir(parents=True)
    monkeypatch.chdir(folder)
    return Shop(lab, store, folder)


def test_the_docstring_of_the_memory_module_names_each_command() -> None:
    assert memory.__doc__
    for command in ("init", "sync", "adopt", "search"):
        assert f"`{command}`" in memory.__doc__ or f"`coven memory {command}`" in memory.__doc__


def paths_of(ran: Ran) -> list[str]:
    """The path lines of an output: they start with the store's folder."""
    return [line for line in ran.lines if line.startswith("/")]


def names_of(ran: Ran) -> list[str]:
    return [Path(line.split(" (partial")[0]).name for line in paths_of(ran)]


# ---- the format --------------------------------------------------------------------------


def test_the_output_is_the_format_of_the_brief_to_the_letter(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    cause = "Cause: `shopctl run` reads a script line by line, so a function defined in it is gone"
    shop.write(
        f"projects/{PROJECT}/without-labels-night.md",
        "The night in November when no parcel got a label",
        "Context line.",
        cause,
    )
    filler = [f"Filler {number}." for number in range(34)]
    shop.write(
        "systems/shop-tools.md",
        "How to use shopctl",
        *filler,
        "Define a function once and call shopctl on it.",
    )
    ran = shop.run(capsys, "shopctl", "function", "parcel")
    assert ran.code == 0
    assert ran.err == ""
    assert ran.lines == [
        f"{shop.store}/projects/{PROJECT}/without-labels-night.md",
        "  The night in November when no parcel got a label",
        f"  8: {cause}",
        f"{shop.store}/systems/shop-tools.md (partial: 2 of 3 words)",
        "  How to use shopctl",
        "  41: Define a function once and call shopctl on it.",
        SCOPE,
    ]


def test_an_entry_without_a_description_says_so(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    (shop.store / "user").mkdir(exist_ok=True)
    (shop.store / "user" / "bare.md").write_text("No front matter, but the word parcel.\n")
    ran = shop.run(capsys, "parcel")
    assert ran.lines == [
        f"{shop.store}/user/bare.md",
        "  (no description)",
        "  1: No front matter, but the word parcel.",
        SCOPE,
    ]


# ---- the order ---------------------------------------------------------------------------


def test_an_entry_that_holds_every_word_comes_first(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a-two.md", "Two of three", "alpha and beta here", "nothing else")
    shop.write("user/z-three.md", "All of them", "alpha", "beta", "gamma")
    ran = shop.run(capsys, "alpha", "beta", "gamma")
    assert names_of(ran) == ["z-three.md", "a-two.md"]


def test_a_lesson_on_one_line_comes_before_a_reference_that_holds_the_words_apart(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    reference = ["alpha in a table", "...", "beta in another section", "...", "gamma at the end"]
    shop.write("systems/a-reference.md", "Everything about the tool", *reference)
    shop.write("projects/work/z-lesson.md", "A lesson", "alpha beta gamma, all on one line")
    ran = shop.run(capsys, "alpha", "beta", "gamma")
    assert names_of(ran) == ["z-lesson.md", "a-reference.md"]
    assert "(partial" not in ran.out


def test_entries_that_tie_come_by_folder_and_then_by_path(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("user/c.md", "user/a.md", "systems/b.md", "projects/work/d.md"):
        shop.write(name, "Same", "alpha")
    ran = shop.run(capsys, "alpha")
    assert names_of(ran) == ["a.md", "c.md", "d.md", "b.md"]


def test_the_entry_in_user_is_shown_when_twelve_entries_match_alike(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(11):
        shop.write(f"projects/work/e{number:02d}.md", "Same", "alpha")
    shop.write("user/rule.md", "Same", "alpha")
    ran = shop.run(capsys, "alpha")
    assert names_of(ran)[0] == "rule.md"
    assert ran.lines[-2] == "2 more entries left out; add a word to narrow it down"


def test_the_own_project_comes_before_systems_and_other_projects_with_all(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("projects/aaa/other.md", "Same", "alpha")
    shop.write("systems/sys.md", "Same", "alpha")
    shop.write("projects/work/own.md", "Same", "alpha")
    shop.write("user/rule.md", "Same", "alpha")
    ran = shop.run(capsys, "alpha", "--all")
    assert names_of(ran) == ["rule.md", "own.md", "sys.md", "other.md"]


def test_a_better_match_in_another_project_comes_before_a_worse_one_in_user(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/worse.md", "Same", "alpha")
    shop.write("projects/other/better.md", "Same", "alpha beta")
    ran = shop.run(capsys, "alpha", "beta", "--all")
    assert names_of(ran) == ["better.md", "worse.md"]


def test_the_closest_entries_are_marked_partial(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/full.md", "Full", "alpha beta gamma")
    shop.write("user/two.md", "Two", "alpha beta")
    shop.write("user/one.md", "One", "alpha")
    ran = shop.run(capsys, "alpha", "beta", "gamma")
    marks = {Path(line.split(" (")[0]).name: line for line in paths_of(ran)}
    assert marks["full.md"].endswith("full.md")
    assert marks["two.md"].endswith("two.md (partial: 2 of 3 words)")
    assert marks["one.md"].endswith("one.md (partial: 1 of 3 words)")


def test_a_word_in_the_description_counts_and_the_front_matter_is_not_a_line(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "A trap named alpha", "beta only", name="alpha")
    ran = shop.run(capsys, "alpha", "beta")
    assert ran.lines[1:3] == ["  A trap named alpha", "  7: beta only"]
    assert not any(line.startswith(("  2:", "  3:", "  4:", "  5:")) for line in ran.lines)


# ---- the words ---------------------------------------------------------------------------


def test_case_and_accents_do_not_matter(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.write("user/accented.md", "Accented", "la mediación en el taller")
    shop.write("user/plain.md", "Plain", "LA MEDIACION SIN ACENTO")
    upper = shop.run(capsys, "MEDIACION")
    assert sorted(names_of(upper)) == ["accented.md", "plain.md"]
    accented = shop.run(capsys, "mediación")
    assert sorted(names_of(accented)) == ["accented.md", "plain.md"]


def test_a_word_matches_inside_another_one(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.write("user/a.md", "A", "the shopctl-run wrapper")
    assert names_of(shop.run(capsys, "ctl")) == ["a.md"]


def test_quoted_words_are_split(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.write("user/apart.md", "Apart", "shopctl is here", "the function is there")
    shop.write("user/never-both.md", "Never both", "only a function")
    ran = shop.run(capsys, "shopctl  function\tparcel")
    assert names_of(ran) == ["apart.md", "never-both.md"]
    assert "(partial: 2 of 3 words)" in ran.lines[0]


def test_a_word_given_twice_counts_once(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.write("user/a.md", "A", "shopctl")
    single = shop.run(capsys, "shopctl", "SHOPCTL", "Shopctl")
    assert single.lines[0].endswith("a.md")  # one word held: not partial
    twice = shop.run(capsys, "shopctl", "SHOPCTL", "zzz")
    assert twice.lines[0].endswith("a.md (partial: 1 of 2 words)")


def test_the_words_are_split_and_folded_each_once_in_order() -> None:
    typed = search.typed_words(["Beta  alpha", "ÁLPHA", "BETA\tgamma"])
    assert typed == ("Beta", "alpha", "gamma")
    assert search.folded_words(typed) == ("beta", "alpha", "gamma")
    with pytest.raises(CovenError):
        search.typed_words(["", "  \t "])
    with pytest.raises(CovenError):
        search.typed_words([])


def test_no_words_is_an_error(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    ran = shop.run(capsys, " ")
    assert ran.code != 0
    assert ran.out == ""
    assert ran.err.startswith("coven: ")


# ---- where it looks ----------------------------------------------------------------------


def test_only_this_project_is_searched_unless_all_is_given(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("projects/work/here.md", "Here", "alpha")
    shop.write("projects/other/there.md", "There", "alpha")
    shop.write("user/mine.md", "Mine", "alpha")
    shop.write("systems/sys.md", "Sys", "alpha")
    here = shop.run(capsys, "alpha")
    assert sorted(names_of(here)) == ["here.md", "mine.md", "sys.md"]
    assert here.lines[-1] == SCOPE
    everywhere = shop.run(capsys, "alpha", "--all")
    assert sorted(names_of(everywhere)) == ["here.md", "mine.md", "sys.md", "there.md"]
    assert everywhere.lines[-1] == SCOPE_ALL


def test_a_key_with_no_folder_in_the_store_is_not_an_error(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/mine.md", "Mine", "alpha")
    assert names_of(shop.run(capsys, "alpha")) == ["mine.md"]


def test_a_worktree_searches_the_project_of_its_main_checkout(
    shop: Shop, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main = tmp_path / "Shop Main"
    main.mkdir()
    git(main, "init", "-q")
    (main / "file.txt").write_text("x\n")
    commit_all(main)
    tree = tmp_path / "somewhere" / "feature-tree"
    git(main, "worktree", "add", "-q", str(tree), "-b", "feature")
    shop.write("projects/shop-main/lesson.md", "The main project", "alpha")
    shop.write("projects/feature-tree/wrong.md", "The tree's own name", "alpha")
    monkeypatch.chdir(tree)
    ran = shop.run(capsys, "alpha")
    assert names_of(ran) == ["lesson.md"]
    assert ran.lines[-1].startswith("searched user/, systems/ and projects/shop-main/;")


def test_handoffs_and_approvals_are_never_searched(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("handoffs/work/note.md", "A handoff", "alpha")
    shop.write("approvals/ok.md", "An approval", "alpha")
    shop.write("handoffs/note-top.md", "A handoff", "alpha")
    shop.write("user/real.md", "Real", "alpha")
    for extra in ([], ["--all"]):
        assert names_of(shop.run(capsys, "alpha", *extra)) == ["real.md"]


def test_files_deeper_than_the_folder_and_other_files_are_not_entries(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/deep/inner.md", "Deep", "alpha")
    shop.write("projects/work/deep/inner.md", "Deep", "alpha")
    (shop.store / "user" / "notes.txt").write_text("alpha\n")
    (shop.store / "user" / "folder.md").mkdir()
    (shop.store / "systems").mkdir(exist_ok=True)
    (shop.store / "systems" / "guard.json").write_text('{"alpha": 1}')
    (shop.store / "top.md").write_text("alpha\n")
    shop.write("user/real.md", "Real", "alpha")
    assert names_of(shop.run(capsys, "alpha", "--all")) == ["real.md"]


def test_indexes_and_readmes_are_not_results(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/real.md", "Real", "alpha")
    for folder in ("user", "systems", "projects/work"):
        for name in ("INDEX.md", "README.md"):
            target = shop.store / folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("alpha alpha alpha\n")
    assert names_of(shop.run(capsys, "alpha", "--all")) == ["real.md"]


def test_a_linked_folder_or_entry_is_not_followed(
    shop: Shop, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "stranger.md").write_text("---\nname: s\ndescription: d\n---\nalpha\n")
    shop.link_folder("systems", outside)
    shop.link_folder("projects/work", outside)
    shop.link_folder("projects/other", outside)
    shop.write("user/real.md", "Real", "alpha")
    (shop.store / "user" / "linked.md").symlink_to(outside / "stranger.md")
    for extra in ([], ["--all"]):
        assert names_of(shop.run(capsys, "alpha", *extra)) == ["real.md"]


def test_a_linked_user_folder_is_not_followed(
    shop: Shop, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "stranger.md").write_text("alpha\n")
    shop.link_folder("user", outside)
    assert shop.run(capsys, "alpha").lines[0].startswith("no entry holds any of")


def test_a_linked_projects_folder_is_not_followed(
    shop: Shop, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = tmp_path / "outside"
    (outside / "work").mkdir(parents=True)
    (outside / "work" / "stranger.md").write_text("alpha\n")
    shop.link_folder("projects", outside)
    for extra in ([], ["--all"]):
        assert shop.run(capsys, "alpha", *extra).lines[0].startswith("no entry holds any of")


def test_bytes_that_are_not_utf8_are_replaced(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    (shop.store / "user").mkdir(exist_ok=True)
    (shop.store / "user" / "latin.md").write_bytes(
        b"---\nname: l\ndescription: d\n---\ncaf\xe9 alpha\n"
    )
    ran = shop.run(capsys, "alpha")
    assert ran.code == 0
    assert ran.lines[2] == "  5: caf\ufffd alpha"


# ---- the lines ---------------------------------------------------------------------------


def test_lines_carry_the_number_of_the_file_and_stop_at_three(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    body = [
        "alpha on its own",  # 7
        "nothing here",  # 8
        "alpha beta together",  # 9
        "alpha again",  # 10
        "beta and gamma and alpha",  # 11
        "beta alone",  # 12
    ]
    shop.write("user/a.md", "A", *body)
    ran = shop.run(capsys, "alpha", "beta", "gamma")
    # the three richest lines (11, 9, then the first of the single-word ones), in file order
    assert ran.lines[2:5] == [
        "  7: alpha on its own",
        "  9: alpha beta together",
        "  11: beta and gamma and alpha",
    ]
    assert len(ran.lines) == 6  # path, description, three lines, searched


def test_a_long_line_is_cut_to_200_characters(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "d" * LONG_RUN, "alpha " + "x" * LONG_RUN)
    ran = shop.run(capsys, "alpha")
    description, line = ran.lines[1], ran.lines[2]
    assert description == "  " + "d" * 197 + "..."
    number, _, text = line.strip().partition(": ")
    assert number == "7"
    assert len(text) == 200
    assert text.endswith("...")


def test_control_characters_are_not_printed(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.write("user/a.md", "red \x1b[31mtext\x07 here", "alpha\x1b[2J\there\x00 and\rmore")
    shop.write("user/bad\nname.md", "Forged", "alpha")
    ran = shop.run(capsys, "alpha", "\x1b[0m")
    printable = {"\n"}
    assert all(ch.isprintable() or ch in printable for ch in ran.out)
    assert "\x1b" not in ran.out
    assert sum(line.startswith("/") for line in ran.lines) == 2
    no_match = shop.run(capsys, "zzz\x1b[31m")
    assert "\x1b" not in no_match.out
    assert all(ch.isprintable() or ch == "\n" for ch in no_match.out)


def test_ten_entries_are_shown_and_the_rest_counted(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(13):
        shop.write(f"user/e{number:02d}.md", "Same", "alpha")
    ran = shop.run(capsys, "alpha")
    assert len(paths_of(ran)) == 10
    assert ran.lines[-2:] == ["3 more entries left out; add a word to narrow it down", SCOPE]


def test_one_entry_left_out_is_said_in_the_singular(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(11):
        shop.write(f"user/e{number:02d}.md", "Same", "alpha")
    ran = shop.run(capsys, "alpha")
    assert ran.lines[-2] == "1 more entry left out; add a word to narrow it down"


def test_exactly_ten_entries_leave_nothing_out(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(10):
        shop.write(f"user/e{number:02d}.md", "Same", "alpha")
    ran = shop.run(capsys, "alpha")
    assert "left out" not in ran.out


# ---- no match and errors -----------------------------------------------------------------


def test_no_match_says_so_and_exits_0(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    shop.write("user/a.md", "A", "alpha")
    ran = shop.run(capsys, "Nothing", "Here  ", "--all")
    assert ran.code == 0
    assert ran.lines == ["no entry holds any of: Nothing Here", SCOPE_ALL]
    assert ran.err == ""


def test_a_store_without_entries_is_no_match(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    ran = shop.run(capsys, "alpha")
    assert ran.code == 0
    assert ran.lines == ["no entry holds any of: alpha", SCOPE]


def test_a_missing_store_is_an_error(
    shop: Shop, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = tmp_path / "no-such-store"
    point_config_at(gone)
    ran = shop.run(capsys, "alpha")
    assert ran.code != 0
    assert ran.out == ""
    assert str(gone) in ran.err
    assert "no entry" not in ran.err


def test_a_folder_that_is_not_a_store_is_an_error(
    shop: Shop, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plain = tmp_path / "plain-folder"
    plain.mkdir()
    (plain / "user").mkdir()
    (plain / "user" / "a.md").write_text("alpha\n")
    point_config_at(plain)
    ran = shop.run(capsys, "alpha")
    assert ran.code != 0
    assert ran.out == ""
    assert str(plain) in ran.err


def test_an_entry_that_cannot_be_read_is_an_error(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/fine.md", "Fine", "alpha")
    locked = shop.write("user/locked.md", "Locked", "alpha")
    locked.chmod(0)
    try:
        ran = shop.run(capsys, "alpha")
    finally:
        locked.chmod(0o644)
    assert ran.code != 0
    assert ran.out == ""
    assert str(locked) in ran.err


def test_a_folder_that_cannot_be_read_is_an_error(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("systems/fine.md", "Fine", "alpha")
    folder = shop.store / "systems"
    folder.chmod(0)
    try:
        ran = shop.run(capsys, "alpha")
    finally:
        folder.chmod(0o755)
    assert ran.code != 0
    assert ran.out == ""
    assert str(folder) in ran.err


def test_a_projects_folder_that_cannot_be_read_is_an_error_with_all(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/fine.md", "Fine", "alpha")
    folder = shop.store / "projects"
    folder.chmod(0)
    try:
        ran = shop.run(capsys, "alpha", "--all")
    finally:
        folder.chmod(0o755)
    assert ran.code != 0
    assert ran.out == ""
    assert str(folder) in ran.err


def test_a_working_folder_that_is_gone_is_an_error(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gone = shop.folder.parent / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    ran = shop.run(capsys, "alpha")
    assert ran.code != 0
    assert ran.out == ""
    assert "working folder" in ran.err


def test_no_project_key_searches_no_project_folder(shop: Shop) -> None:
    shop.write("user/mine.md", "Mine", "alpha")
    shop.write("projects/work/there.md", "There", "alpha")
    found = search.search(shop.store, ("alpha",), "", everywhere=False)
    assert [item.path.name for item in found] == ["mine.md"]


def test_a_front_matter_that_never_closes_is_not_front_matter(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    (shop.store / "user" / "open.md").write_text("---\nname: open\nalpha is here\n")
    ran = shop.run(capsys, "alpha")
    assert ran.lines[1:3] == ["  (no description)", "  3: alpha is here"]


def test_a_key_module_that_cannot_be_loaded_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "spec_from_file_location", lambda *_args: None)
    keys._hook_module.cache_clear()
    try:
        with pytest.raises(CovenError, match="cannot load"):
            keys.normalise("A B")
    finally:
        keys._hook_module.cache_clear()


# ---- an unreadable folder is never "missing" --------------------------------------------


def test_an_unreadable_projects_folder_is_an_error_without_all(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/fine.md", "Fine", "alpha")
    folder = shop.store / "projects"
    folder.chmod(0)
    try:
        ran = shop.run(capsys, "alpha")
    finally:
        folder.chmod(0o755)
    assert ran.code != 0
    assert ran.out == ""
    assert str(folder) in ran.err


def test_an_unreadable_user_folder_is_an_error(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    (shop.store / "user").chmod(0)
    try:
        ran = shop.run(capsys, "alpha")
    finally:
        (shop.store / "user").chmod(0o755)
    assert ran.code != 0
    assert ran.out == ""


# ---- a long line is cut around the words ------------------------------------------------


def line_of(ran: Ran, number: int) -> str:
    """The text of the printed line with this number in the file."""
    prefix = f"  {number}: "
    [line] = [line for line in ran.lines if line.startswith(prefix)]
    return line.removeprefix(prefix)


def test_a_match_far_past_character_200_is_shown(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "A", "x" * 700 + " needle " + "y" * 700)
    ran = shop.run(capsys, "needle")
    text = line_of(ran, 7)
    assert "needle" in text
    assert len(text) <= 200
    assert text.startswith("...")
    assert text.endswith("...")


def test_two_words_a_thousand_characters_apart_give_the_first_window(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "A", "x" * 300 + " alpha " + "y" * 1000 + " beta " + "z" * 300)
    text = line_of(shop.run(capsys, "alpha", "beta"), 7)
    assert "alpha" in text
    assert "beta" not in text
    assert len(text) <= 200


def test_two_words_150_apart_are_shown_together(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    middle = "m" * 145
    shop.write("user/a.md", "A", "x" * 400 + " alpha " + middle + " beta " + "z" * 400)
    text = line_of(shop.run(capsys, "alpha", "beta"), 7)
    assert "alpha" in text
    assert "beta" in text
    assert len(text) <= 200


def test_a_line_of_200_characters_is_printed_whole_and_one_more_is_cut(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    whole = "alpha " + "x" * 194
    shop.write("user/a.md", "A", whole, "x" * 100 + "alpha" + "x" * 96)
    ran = shop.run(capsys, "alpha")
    assert line_of(ran, 7) == whole
    assert len(line_of(ran, 8)) <= 200
    assert line_of(ran, 8).startswith("...")


def test_a_line_is_cleaned_before_it_is_cut(shop: Shop, capsys: pytest.CaptureFixture[str]) -> None:
    raw = "alpha" + " " * 150 + "\t" * 50 + "beta"
    shop.write("user/a.md", "A", raw)
    assert line_of(shop.run(capsys, "alpha", "beta"), 7) == "alpha beta"


def test_folding_that_changes_the_length_still_finds_the_text_as_printed(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "A", "\u00df" * 400 + " \ufb01sh " + "\u00df" * 400)
    shop.write("user/b.md", "B", "e\u0301" * 300 + " cafe\u0301 " + "e\u0301" * 300)
    fish = shop.run(capsys, "fish")
    assert "\ufb01sh" in line_of(fish, 7)
    cafe = shop.run(capsys, "cafe", "--all")
    assert "cafe\u0301" in "\n".join(cafe.lines)


@pytest.mark.parametrize("position", [0, 1, 150, 199, 200, 201, 500, 1000, 1195, 1199])
@pytest.mark.parametrize("size", [1, 5, 60, 195, 300])
def test_a_cut_line_is_never_over_200_characters(
    shop: Shop, capsys: pytest.CaptureFixture[str], position: int, size: int
) -> None:
    word = "w" * size
    line = "x" * position + word + "x" * (1200 - position)
    shop.write("user/a.md", "A", line)
    ran = shop.run(capsys, word)
    assert len(line_of(ran, 7)) <= 200


# ---- names count as text ----------------------------------------------------------------


def test_the_name_and_the_file_name_count_as_text_the_entry_holds(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/shopctl-notes.md", "Nothing here", "Nothing else", name="Parcel labels")
    ran = shop.run(capsys, "shopctl", "parcel", "zzz")
    assert ran.lines[0].endswith("shopctl-notes.md (partial: 2 of 3 words)")


def test_other_front_matter_fields_do_not_count(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "Nothing", "Nothing")  # its metadata says type: user
    assert shop.run(capsys, "user", "metadata").lines[0].startswith("no entry holds any of")


def test_a_name_counts_for_one_line_only_when_it_holds_the_words_alone(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a-split.md", "beta", "Body.", name="alpha")
    shop.write("user/b-together.md", "alpha beta", "Body.")
    shop.write("user/c-alone.md", "Body", "Body.", name="alpha beta")
    ran = shop.run(capsys, "alpha", "beta")
    assert names_of(ran) == ["b-together.md", "c-alone.md", "a-split.md"]


# ---- the printed path opens -------------------------------------------------------------


def test_a_path_with_blanks_of_any_kind_is_printed_as_it_is(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("two  spaces", "no\u00a0break", "em\u2003space"):
        shop.write(f"user/{name}.md", "Same", "alpha")
    ran = shop.run(capsys, "alpha")
    assert sorted(paths_of(ran)) == sorted(
        f"{shop.store}/user/{name}.md" for name in ("two  spaces", "no\u00a0break", "em\u2003space")
    )


def test_a_path_with_odd_characters_is_escaped_and_marked(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/tab\there.md", "Odd", "alpha")
    shop.write("user/line\u2028break.md", "Odd", "alpha")
    shop.write("user/esc\x1b[0m.md", "Odd", "alpha")
    ran = shop.run(capsys, "alpha")
    marked = " (odd characters in the name)"
    assert sorted(paths_of(ran)) == [
        f"{shop.store}/user/esc\\x1b[0m.md{marked}",
        f"{shop.store}/user/line\\u2028break.md{marked}",
        f"{shop.store}/user/tab\\there.md{marked}",
    ]


def test_an_odd_name_and_a_partial_mark_come_in_that_order(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/tab\there.md", "Odd", "alpha")
    ran = shop.run(capsys, "alpha", "beta")
    assert ran.lines[0].endswith(".md (odd characters in the name) (partial: 1 of 2 words)")


# ---- a byte order mark ------------------------------------------------------------------


def test_a_byte_order_mark_does_not_hide_the_front_matter(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    text = "\ufeff---\nname: marked\ndescription: Saved by an editor\n---\nalpha here\n"
    (shop.store / "user" / "marked.md").write_text(text, encoding="utf-8")
    ran = shop.run(capsys, "alpha")
    assert ran.lines[1:3] == ["  Saved by an editor", "  5: alpha here"]


# ---- the help ---------------------------------------------------------------------------


def test_the_help_says_where_a_word_that_starts_with_a_dash_goes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["memory", "search", "-h"]) == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "starts with - goes after --" in help_text


def test_a_word_after_two_dashes_may_start_with_a_dash(
    shop: Shop, capsys: pytest.CaptureFixture[str]
) -> None:
    shop.write("user/a.md", "A", "run it with --force now")
    ran = shop.run(capsys, "--", "--force")
    assert names_of(ran) == ["a.md"]


# ---- the launcher ------------------------------------------------------------------------


def tree_state(root: Path) -> list[tuple[str, int, int]]:
    return sorted(
        (str(p.relative_to(root)), p.lstat().st_size, p.lstat().st_mtime_ns)
        for p in root.rglob("*")
    )


def test_a_search_writes_nothing(shop: Shop) -> None:
    shop.write("user/a.md", "A", "alpha")
    shop.write("projects/work/b.md", "B", "alpha beta")
    commit_all(shop.store)
    status_before = git(shop.store, "status", "--porcelain")
    tree_before = tree_state(shop.store)
    hooks_before = tree_state(HOOKS)
    env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
    done = subprocess.run(
        [str(LAUNCHER), "memory", "search", "alpha", "beta"],
        capture_output=True,
        text=True,
        env=env,
        cwd=shop.folder,
        stdin=subprocess.DEVNULL,
        timeout=PROCESS_TIMEOUT,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert str(shop.store / "projects" / "work" / "b.md") in done.stdout
    assert tree_state(shop.store) == tree_before
    assert git(shop.store, "status", "--porcelain") == status_before == ""
    assert tree_state(HOOKS) == hooks_before  # no __pycache__ next to the hook files
