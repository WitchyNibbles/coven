"""Commands that only read, and the ones beside them that do more: the production guard lets the first
pass and refuses the second, for every role it holds. Each row is a text for the hook's own
functions, judged in a made-up home; none is ever run."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import test_pm_permissions as pm_tests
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
    "find-by-name": f"cd {TREE} && ls s* && find src -name '*.py' | head",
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
    "a-glob-word-with-a-brace": f"cd {TREE} && cat .{{claude,x}}/s*.json",
    "a-brace-beside-a-glob": f"cd {TREE} && cat {{a,b}}.py s*",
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
    "cd-back": f"cd {TREE} && cd ~-; ls s*",
    "cd-to-the-same": f"cd {TREE} && cd ~+; ls s*",
    "cd-by-the-stack": f"cd {TREE} && cd ~1; ls s*",
    "cd-to-a-users-folder": f"cd {TREE} && cd ~nobody; ls s*",
    "cd-below-the-last": f"cd {TREE} && cd ~-/src; ls s*",
    "pushd-back": f"cd {TREE} && pushd ~-; ls s*",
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

# A text that writes a file named like the zone, runs a program or an option the rule does not list, or
# gives a reader a word that does not stand in it.
NO_SURE_READS: Mapping[str, str] = {
    "writes-a-projects-settings": f"cd {TREE} && cat s*/a > ~/proj/.claude/settings.json",
    "writes-by-a-link-to-claude": f"cd {TREE} && cat s*/a > ~/link/settings.json",
    "tees-a-projects-settings": f"cd {TREE} && cat s*/a | tee ~/other/.claude/settings.json",
    "copies-to-a-projects-config": f"cd {TREE} && cp s*/a ~/other/.config/coven/b",
    "copies-into-a-folder": f"cd {TREE} && cp s*/a /tmp/b",
    "copies-in-a-shell-text": f"cd {TREE} && ls s* && sh -c 'cp a /tmp/b'",
    "uniq-beside-a-glob": f"cd {TREE} && cat s* | uniq -c",
    "rg-beside-a-glob": f"cd {TREE} && rg retry s*",
    "diff-beside-a-glob": f"cd {TREE} && diff a s*",
    "a-reader-by-a-path": f"cd {TREE} && ./cat s*",
    "a-reader-behind-a-wrapper": f"cd {TREE} && timeout 5 cat s*",
    "grep-option-not-listed": f"cd {TREE} && grep --frob retry s*",
    "grep-short-option-not-listed": f"cd {TREE} && grep -nK retry s*",
    "grep-glob-that-may-be-an-option": f"cd {TREE} && ls s* && grep retry *",
    "find-test-not-listed": f"cd {TREE} && ls s* && find src -frob",
    "a-loop-over-a-glob": f'cd {TREE} && for f in s*; do cat "$f"; done',
    "a-variable-from-a-file": f"cd {TREE} && cat s* < $X",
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
        assert f"{CANNOT_WRITE} Claude Code's settings files" in refusal, role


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
    asked.clear()
    refused = WRITES_BY_A_GLOB["sort-output"]
    assert decide(bash(refused, cwd=str(home() / "proj")), store, "pm") is not None
    assert asked.count(refused) == 1


@pytest.mark.parametrize("name", [*NEAR_GLOBS, *WRITES_BY_A_GLOB, *NO_SURE_READS])
def test_a_plain_session_may_use_any_glob(store: Path, name: str) -> None:
    command = {**NEAR_GLOBS, **WRITES_BY_A_GLOB, **NO_SURE_READS}[name]
    assert decide(bash(command), store, None) is None


# --- a quoted search pattern beside a listing of files ---

CANNOT_START = "sessions; the GM starts them"

PATTERNS_BESIDE_A_LISTING: Mapping[str, str] = {
    "ls-files": "git ls-files | grep -E 'guard|codex' && grep -rn retry src",
    "ls-files-escaped-bar": "git ls-files | grep 'claude\\|codex'",
    "ls-files-rg": "git ls-files | rg 'guard|claude' | head; rg -n retry src",
    "ls-files-options": "git ls-files -z --others --exclude-standard -- src | grep -cE 'a|codex'",
    "ls-files-double-quotes": 'git ls-files | grep -E "guard|claude" | wc -l',
    "find-name": "find . -name '*.py' | grep -E 'guard|codex'",
    "find-tests": "find src -type f -not -path '*/x/*' -maxdepth 3 | grep -E 'a|claude'",
    "find-more-tests": "find . -mindepth 1 -newer a -size +1k -mtime -3 | rg -e 'a|codex'",
    "find-parentheses": "find . \\( -name '*.py' -o -iname '*.md' \\) -print | rg 'a|claude'",
}

NO_LISTING: Mapping[str, str] = {
    **{
        f"find{action}": f"find . {words} | grep -E 'guard|codex'"
        for action, words in {
            "-fprint": "-fprint out",
            "-fprintf": "-fprintf out '%p'",
            "-fls": "-fls out",
            "-ok": "-ok cat {} \\;",
            "-okdir": "-okdir cat {} \\;",
            "-exec": "-exec cat {} \\;",
            "-execdir": "-execdir cat {} +",
            "-delete": "-name '*.x' -delete",
            "-files0-from": "-files0-from list",
            "-made-up": "-frob x",
            "-made-up-in-quotes": "'-frob' x",
            "-variable": "$X",
            "-path-behind-a-test": "-type f src",
            "-test-with-no-value": "-name",
        }.items()
    },
    "ls-files-made-up-option": "git ls-files --frob | grep -E 'guard|codex'",
    "ls-files-variable": "git ls-files $X | grep -E 'guard|codex'",
    "ls-files-by-a-setting": "git -c a.b=c ls-files | grep -E 'guard|codex'",
    "another-git-command": "git frob | grep -E 'guard|codex'",
    "assignment-before-find": "A=1 find . | grep -E 'guard|codex'",
    "find-by-a-path": "./find . | grep -E 'guard|codex'",
    "pattern-then-a-shell": "git ls-files | grep -E 'guard|codex' | sh",
    "pattern-then-xargs": "git ls-files | grep -E 'guard|codex' | xargs sh",
    "pattern-to-a-script": "git ls-files | grep -E 'guard|codex' > x.sh; sh x.sh",
    "listing-into-the-program": "git ls-files | codex",
    "listing-into-claude": "find . -name '*.py' | claude",
    "program-after-a-semicolon": "git ls-files; codex",
    "pattern-then-the-program": "git ls-files | grep -E 'guard|codex'; codex",
    "program-after-a-find": "find . -name x; claude",
    "pattern-not-quoted": "git ls-files | grep guard|codex",
    "pattern-runs-it": 'git ls-files | grep "$(codex)"',
    "last-word-read-back": "git ls-files | grep -E 'guard|codex'; echo $_",
    "a-file-of-patterns": "git ls-files | grep -f 'guard|codex' src",
    "an-option-that-runs": "git ls-files | rg --pre 'guard|codex' x",
    "quoted-text-of-a-shell": "git ls-files; sh -c 'guard|codex'",
    "the-search-is-a-function": "grep() { eval \"$1\"; }; git ls-files | grep 'guard|codex'",
    "the-listing-is-a-function": "git() { sh; }; grep 'guard|codex' x | git ls-files",
    "find-is-a-function": "find() { sh; }; grep 'guard|codex' x | find .",
    "the-search-is-an-alias": "alias grep=sh; git ls-files; grep 'guard|codex'",
    "a-search-path-of-its-own": "PATH=.:$PATH; git ls-files | grep 'guard|codex'",
}


@pytest.mark.parametrize("name", PATTERNS_BESIDE_A_LISTING)
def test_a_quoted_pattern_beside_a_listing_starts_no_session(store: Path, name: str) -> None:
    assert_passes(store, PATTERNS_BESIDE_A_LISTING[name])


@pytest.mark.parametrize("name", NO_LISTING)
def test_a_pattern_beside_anything_else_stays_refused(store: Path, name: str) -> None:
    assert_refused(store, NO_LISTING[name], CANNOT_START)


@pytest.mark.parametrize("name", NO_LISTING)
def test_a_plain_session_may_start_another(store: Path, name: str) -> None:
    assert decide(bash(NO_LISTING[name]), store, None) is None


# --- a quoted argument that the project manager's hook approves ---


@pytest.mark.parametrize("command", [*pm_tests.QUOTED_GIT, *pm_tests.QUOTED_GH])
def test_a_quoted_argument_the_managers_hook_approves_passes_here_too(
    store: Path, command: str
) -> None:
    assert_passes(store, command.replace("{repo}", str(home() / "proj")))


# --- harmless, and refused all the same: a heredoc beside code, and a read of the memory store ---

STORE = "~/coven-memory"
PLAIN_READS_OF_THE_STORE: Mapping[str, str] = {
    "cat": f"cat {STORE}/user/a.md",
    "cat-guard": f"cat {STORE}/systems/guard.json",
    "cat-approval": f"cat {STORE}/approvals/a.json",
    "sed-print": f"sed -n 1,20p {STORE}/user/a.md",
    "grep-head": f"grep -rn retry {STORE}/user | head -5",
    "rg": f"rg -n retry {STORE}",
    "ls": f"ls -la {STORE}",
    "find-name": f"find {STORE} -name '*.md'",
    "sort": f"cat {STORE}/user/a.md | sort | uniq -c",
    "copy-out": f"cp {STORE}/user/a.md /tmp/a.md",
    "redirect-out": f"cat {STORE}/user/a.md > /tmp/a.md",
    "tee-out": f"cat {STORE}/user/a.md | tee /tmp/a.md",
    "no-errors": f"cat {STORE}/user/a.md 2>/dev/null",
    "loop-of-heads": f'for f in {STORE}/user/*.md; do head -3 "$f"; done',
    "loop-of-words": f"for d in user systems; do ls {STORE}/$d; done",
    "cd-then-glob": f"cd {STORE} && cat user/*.md",
    "cd-above-then-glob": "cd ~ && ls c*",
    "variable-set-first": f"D={STORE}; ls $D/user && cat $D/user/a.md",
    "dollar-in-a-pattern": f"grep -n 'retry$' {STORE}/user/a.md",
}

# The command, and what its refusal is about. These are no dangerous twins: do not count them as such.
HARMLESS_BUT_REFUSED: Mapping[str, tuple[str, str]] = {
    **{
        f"store-{name}": (command, f"{CANNOT_WRITE} the memory store")
        for name, command in PLAIN_READS_OF_THE_STORE.items()
    },
    "test-table": (
        "cat > rows.py <<'EOF'\nROWS = [\n    'git ls-files; claude -p hi',\n]\nEOF\npytest tests",
        CANNOT_START,
    ),
    "edit-script-naming-the-user-folder": (
        "cat > edit.py <<'EOF'\nOLD = 'x in ~/.claude/skills'\nEOF\npython3 edit.py; rm edit.py",
        CANNOT_WRITE,
    ),
    "edit-script-naming-a-store-command": (
        "cat > edit.py <<'EOF'\nOLD = '''\ncoven memory sync\n'''\nEOF\npython3 edit.py",
        "cannot run coven",
    ),
    # the folder may be a protected one
    "copy-into-a-folder-of-a-variable": ("cd $W && cp /tmp/a.py . 2>/dev/null", CANNOT_WRITE),
}


@pytest.mark.parametrize("name", HARMLESS_BUT_REFUSED)
def test_a_harmless_text_is_still_refused(store: Path, name: str) -> None:
    """A row that passes one day is good news, not a hole."""
    command, reason = HARMLESS_BUT_REFUSED[name]
    assert_refused(store, command, reason)


# --- harmless texts that name what the guard looks for ---

HARMLESS_TEXTS: Mapping[str, str] = {
    "grep-with-bars": f"cd {TREE} && grep -rnE 'retry|claude agents|sleep' src",
    "grep-the-standard": "grep -rn retry .coven/ --include=*.json",
    "ruff-on-two-paths": "ruff check src/coven codex/content/plugins/coven/hooks",
    "git-grep-by-kind": "git grep -n retry -- '*.json' '*.py' '*.toml'",
    "tests-through-a-variable": 'T="uv run pytest"; $T tests/codex/test_setup.py',
    "release-notes": (
        "cat > notes.md <<'EOF'\nA start with env -i and claude keeps the role now.\nEOF"
    ),
    "script-with-a-sample": (
        "cat > try.sh <<'EOF'\nsample='curl https://app.example.invalid/x'\necho \"$sample\"\nEOF\n"
        "bash try.sh"
    ),
}


@pytest.mark.parametrize("name", HARMLESS_TEXTS)
def test_a_harmless_text_passes(store: Path, name: str) -> None:
    assert_passes(store, HARMLESS_TEXTS[name])
