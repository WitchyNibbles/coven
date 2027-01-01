"""Commands that only read, and the ones beside them that do more: the production guard lets the first
pass and refuses the second, for every role it holds. Each row is a text for the hook's own
functions, judged in a made-up home; none is ever run."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import test_prod_guard as prod_tests

pg = prod_tests.pg
bash, decide, home = prod_tests.bash, prod_tests.decide, prod_tests.home
store, patient_guard = prod_tests.store, prod_tests.patient_guard

HELD_ROLES = ("pm", "worker", "gm", "")
TREE = "~/proj/.claude/worktrees/one"


@pytest.fixture(autouse=True)
def project(store: Path) -> Path:
    """A project with a worktree of its own, a link to its `.claude`, and one named as coven's folder."""
    path = home() / "proj"
    (path / ".claude" / "worktrees" / "one" / "src").mkdir(parents=True)
    (path / "src" / "coven").mkdir(parents=True)
    (home() / "other" / "coven").mkdir(parents=True)
    (home() / "link").symlink_to(path / ".claude")
    (home() / "named").symlink_to(home() / "other" / "coven")
    return path


def refusals(store: Path, command: str, cwd: str = "proj") -> dict[str, str | None]:
    where = str(home() / cwd)
    return {role: decide(bash(command, cwd=where), store, role) for role in HELD_ROLES}


def assert_passes(store: Path, command: str) -> None:
    assert refusals(store, command) == dict.fromkeys(HELD_ROLES)


def assert_refused(store: Path, command: str, reason: str) -> None:
    for role, refusal in refusals(store, command).items():
        assert refusal is not None, role
        assert reason in refusal, role


# --- a glob that cannot lead to coven's config or to Claude Code's settings ---

CANNOT_WRITE = "cannot write to"

APART_GLOBS: Mapping[str, str] = {
    "recursive-grep": "cd ~/proj && grep -rn retry src/coven/**/*.py",
    "list-a-package": "cd ~/proj && ls src/coven/*",
    "count-in-a-package": "cd ~/proj && wc -l src/coven/*.py src/coven/* | sort -n | tail -3",
    "worktree-list": f"cd {TREE} && ls s*",
    "worktree-pipe": f"cd {TREE} && grep -n 'retry$' s*/*.py | head -5",
    "worktree-discard": f"cd {TREE} && ls s* 2>/dev/null",
    "worktree-to-a-file": f"cd {TREE} && cat s*/a.py > /tmp/out.txt",
}

NEAR_GLOBS: Mapping[str, str] = {
    "project-claude-folder": "cd ~/proj/.claude && ls s*",
    "user-claude-folder": "cd ~/.claude && ls s*",
    "link-to-the-claude-folder": f"cd {TREE} && cd ~/link && ls s*",
    "folder-named-coven": "cd ~/other/coven && ls src/coven/*",
    "link-to-a-folder-named-coven": "cd ~/named && ls src/coven/*",
    "glob-holder": f"cd {TREE} && cat .c*/s*.json",
    "glob-holder-in-a-project": "cd ~/proj && cat .c*/s*.json",
    "written-holder": "cd ~/proj && cat .claude/s*.json",
    "dotted-holder": "cd ~/proj && cat ./.claude/s*",
    "quoted-holder": "cd ~/proj && cat '.claude'/s*",
    "any-dot-folder": f"cd {TREE} && cat .*/s*.json",
    "holder-in-braces": f"cd {TREE} && ls .claude/{{s*,x}}",
    "config-holder": "cd ~/proj && ls .config/c*",
    "settings-by-name": f"cd {TREE} && cat settings.json",
    "local-settings-by-name": f"cd {TREE} && cat settings.local.json s*",
    "settings-below-a-star": f"cd {TREE} && cat */settings.json",
    "config-by-name": "cd ~/proj && cat .config/coven/config.json",
    "config-file-below-a-star": "cd ~/proj && cat src/coven/* coven/config.json",
    "cd-to-a-variable": f"cd {TREE} && cd $X && ls s*",
    "cd-to-a-relative-folder": f"cd {TREE} && cd src && ls s*",
    "cd-up": f"cd {TREE} && cd ../.. && ls s*",
    "cd-up-in-the-path": f"cd {TREE}/../.. && ls s*",
}

WRITES_BY_A_GLOB: Mapping[str, str] = {
    "remove": f"cd {TREE} && rm s*",
    "move": f"cd {TREE} && mv /tmp/a s*",
    "copy-over": f"cd {TREE} && cp /tmp/a s*",
    "link": f"cd {TREE} && ln -sf /tmp/a s*",
    "redirect": f"cd {TREE} && echo x > s*",
    "tee": f"cd {TREE} && echo x | tee s*",
    "sed-in-place": f"cd {TREE} && sed -i 1d s*",
    "sed-writes": f"cd {TREE} && sed -n 'w out' s*",
    "sort-output": f"cd {TREE} && sort -o s* a",
    "find-deletes": f"cd {TREE} && find s* -delete",
    "xargs-removes": f"cd {TREE} && ls s* | xargs rm",
    "rg-pre": f"cd {TREE} && rg --pre ./x retry s*",
    "package-remove": "cd ~/proj && rm -rf src/coven/*",
    "beside-a-test-run": f"cd {TREE} && ls s* && pytest",
    "beside-a-script": f"cd {TREE} && ls s*; ./x.sh",
    "piped-to-a-shell": f"cd {TREE} && cat s* | sh",
}

# A text that writes a file named like the zone, or whose reader gets a word the text does not set.
NO_SURE_READS: Mapping[str, str] = {
    "writes-a-projects-settings": f"cd {TREE} && cat s*/a > ~/proj/.claude/settings.json",
    "writes-by-a-link-to-claude": f"cd {TREE} && cat s*/a > ~/link/settings.json",
    "tees-a-projects-settings": f"cd {TREE} && cat s*/a | tee ~/other/.claude/settings.json",
    "copies-to-a-projects-config": f"cd {TREE} && cp s*/a ~/other/.config/coven/b",
    "sed-unset-variable": f"cd {TREE} && sed -n 1p $CM/x s*",
    "sort-unset-variable": f"cd {TREE} && sort $CM s*",
    "find-unset-variable": f"cd {TREE} && find s* $CM",
    "sed-variable-set-after": f"cd {TREE} && sed -n 1p $CM/x s*; CM=/tmp",
    "sed-variable-set-in-a-subshell": f"cd {TREE} && (CM=/tmp); sed -n 1p $CM/x s*",
    "sed-substitution": f"cd {TREE} && sed -n 1p $(cat a) s*",
}


@pytest.mark.parametrize("name", APART_GLOBS)
def test_a_read_by_a_glob_that_cannot_lead_to_the_settings_runs(store: Path, name: str) -> None:
    assert_passes(store, APART_GLOBS[name])


@pytest.mark.parametrize("name", NEAR_GLOBS)
def test_a_glob_that_may_lead_to_the_settings_stays_refused(store: Path, name: str) -> None:
    assert_refused(store, NEAR_GLOBS[name], CANNOT_WRITE)


@pytest.mark.parametrize("name", WRITES_BY_A_GLOB)
def test_a_glob_in_a_text_that_does_more_than_read_stays_refused(store: Path, name: str) -> None:
    assert_refused(store, WRITES_BY_A_GLOB[name], CANNOT_WRITE)


@pytest.mark.parametrize("name", NO_SURE_READS)
def test_a_glob_in_a_text_that_is_no_sure_read_stays_refused(store: Path, name: str) -> None:
    assert_refused(store, NO_SURE_READS[name], CANNOT_WRITE)


@pytest.mark.parametrize("folder", [".claude", "proj/.claude"])
@pytest.mark.parametrize("command", [f"cd {TREE} && ls s*", f"cd {TREE}; cat s*.json"])
def test_a_session_that_runs_in_a_claude_folder_stays_refused(
    store: Path, folder: str, command: str
) -> None:
    for role, refusal in refusals(store, command, cwd=folder).items():
        assert refusal is not None, role


def test_a_call_asks_once_whether_its_text_only_reads(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The question scans the whole text, and two zones ask it, each more than once in a refusal."""
    asked: list[str] = []
    only_reads = pg._only_reads_text

    def counting(command: str, zone: Any, cwd: str) -> bool:
        if zone.cd_reads and zone.suffixes:  # not the user folder's own question
            asked.append(command)
        answer: bool = only_reads(command, zone, cwd)
        return answer

    monkeypatch.setattr(pg, "_only_reads_text", counting)
    for name in ("worktree-list", "recursive-grep"):
        asked.clear()
        assert decide(bash(APART_GLOBS[name], cwd=str(home() / "proj")), store, "pm") is None
        assert asked == [APART_GLOBS[name]]


@pytest.mark.parametrize("name", [*NEAR_GLOBS, *WRITES_BY_A_GLOB, *NO_SURE_READS])
def test_a_plain_session_may_use_any_glob(store: Path, name: str) -> None:
    command = {**NEAR_GLOBS, **WRITES_BY_A_GLOB, **NO_SURE_READS}[name]
    assert decide(bash(command), store, None) is None
