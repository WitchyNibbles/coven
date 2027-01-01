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
    "a-glob-word-with-a-brace": f"cd {TREE} && cat .{{claude,x}}/s*.json",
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
    "copies-into-a-folder": f"cd {TREE} && cp s*/a /tmp/b",
    "copies-in-a-shell-text": f"cd {TREE} && ls s* && sh -c 'cp a /tmp/b'",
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
    for text in (
        APART_GLOBS["worktree-list"],
        PLAIN_READS["grep-head"],
        PLAIN_READS["cd-then-glob"],
    ):
        asked.clear()
        assert decide(bash(text, cwd=str(home() / "proj")), store, "pm") is None
        assert asked == [text]
    for text in (WRITES_BY_A_GLOB["beside-a-test-run"], STORE_WRITES["sort-output"]):
        asked.clear()
        assert decide(bash(text, cwd=str(home() / "proj")), store, "pm") is not None
        assert asked.count(text) == 1


@pytest.mark.parametrize("name", [*NEAR_GLOBS, *WRITES_BY_A_GLOB, *NO_SURE_READS])
def test_a_plain_session_may_use_any_glob(store: Path, name: str) -> None:
    command = {**NEAR_GLOBS, **WRITES_BY_A_GLOB, **NO_SURE_READS}[name]
    assert decide(bash(command), store, None) is None


# --- a text that only reads, of the memory store and the plugins folder ---

STORE = "~/coven-memory"
PLUGINS = "~/.claude/plugins"

PLAIN_READS: Mapping[str, str] = {
    "cat": f"cat {STORE}/user/a.md",
    "cat-guard": f"cat {STORE}/systems/guard.json",
    "cat-approval": f"cat {STORE}/approvals/a.json",
    "cat-plugin": f"cat {PLUGINS}/cache/x/SKILL.md",
    "sed-print": f"sed -n 1,20p {STORE}/user/a.md",
    "grep-head": f"grep -rn retry {STORE}/user {PLUGINS} | head -5",
    "rg": f"rg -n retry {STORE}",
    "ls": f"ls -la {STORE} {PLUGINS}",
    "find-name": f"find {STORE} -name '*.md'",
    "sort": f"cat {STORE}/user/a.md | sort -u",
    "no-errors": f"cat {STORE}/user/a.md 2>/dev/null",
    "errors-with-the-output": f"cat {STORE}/user/a.md 2>&1 | head",
    "loop-of-heads": f'for f in {STORE}/user/*.md; do head -3 "$f"; done',
    "loop-of-words": f"for d in user systems; do ls {STORE}/$d; done",
    "cd-then-glob": f"cd {STORE} && cat user/*.md",
    "cd-above-then-glob": "cd ~ && ls c*",
    "variable-set-first": f"D={STORE}; ls $D/user && cat $D/user/a.md",
    "dollar-in-a-pattern": f"grep -n 'retry$' {STORE}/user/a.md",
}

STORE_WRITES: Mapping[str, str] = {
    "redirect": f"cat /tmp/a > {STORE}/user/a.md",
    "append": f"cat /tmp/a >> {STORE}/user/a.md",
    "redirect-after-cd": f"cd {STORE} && cat /tmp/a > user/a.md",
    "redirect-to-a-plugin": f"cat /tmp/a > {PLUGINS}/cache/x/SKILL.md",
    "redirect-by-a-loop": f'for f in {STORE}/user/*; do cat /tmp/a > "$f"; done',
    "redirect-by-a-variable": f"D={STORE}; cat /tmp/a > $D/a.md",
    "redirect-by-a-substitution": f"cat /tmp/a > $(ls {STORE}/user/a.md)",
    "redirect-to-a-file": f"cat {STORE}/user/a.md > /tmp/a.md",
    "errors-to-a-file": f"cat {STORE}/user/a.md 2> /tmp/a.md",
    "tee-to-a-file": f"cat {STORE}/user/a.md | tee /tmp/a.md",
    "copy-out-of-the-store": f"cp {STORE}/user/a.md /tmp/a.md",
    "uniq": f"cat {STORE}/user/a.md | sort | uniq -c",
    "a-reader-by-a-path": f"./cat {STORE}/user/a.md",
    "copy-in": f"cp /tmp/a {STORE}/user/a.md",
    "copy-in-by-a-variable": f"D={STORE}; cp /tmp/a $D/a.md",
    "copy-into-a-folder-option": f"cp -t {STORE} /tmp/a",
    "move": f"mv {STORE}/user/a.md /tmp/a.md",
    "link": f"ln -sf /tmp/a {STORE}/user/a.md",
    "remove": f"rm {STORE}/user/a.md",
    "remove-in-a-loop": f'for f in {STORE}/user/*; do rm "$f"; done',
    "remove-beside-a-read": f"ls {STORE}; rm -r {STORE}/user",
    "remove-in-a-shell-text": f"ls {STORE} && sh -c 'rm -r {STORE}/user'",
    "sed-in-place": f"sed -i 1d {STORE}/user/a.md",
    "sed-writes": f"sed -n 'w {STORE}/user/b.md' {STORE}/user/a.md",
    "sed-runs": f"sed -n '1e rm x' {STORE}/user/a.md",
    "tee": f"cat /tmp/a | tee {STORE}/user/a.md",
    "sort-output": f"sort -o {STORE}/user/a.md {STORE}/user/a.md",
    "sort-program": f"sort --compress-program=./x {STORE}/user/a.md",
    "uniq-output": f"uniq /tmp/a {STORE}/user/a.md",
    "find-deletes": f"find {STORE} -name '*.md' -delete",
    "find-runs": f"find {STORE} -name '*.md' -exec cat {{}} +",
    "find-prints-to-a-file": f"find {STORE} -fprint {STORE}/list",
    "xargs-removes": f"ls {STORE}/user/* | xargs rm",
    "rg-pre": f"rg --pre ./x retry {STORE}",
    "rg-pre-in-braces": f"rg {{--pre,./x}} retry {STORE}",
    "git-status": f"git -C {STORE} status",
    "git-after-cd": f"cd {STORE} && git log --oneline",
    "beside-a-test-run": f"cat {STORE}/user/a.md; pytest",
    "script-in-the-store": f"bash {STORE}/x.sh",
    "script-by-its-path": f"{STORE}/x.sh",
    "piped-to-a-shell": f"cat {STORE}/user/a.md | sh",
    "run-in-two-steps": f"cat {STORE}/user/a.md > /tmp/x.sh; sh /tmp/x.sh",
    "sourced": f"source {STORE}/user/a.sh",
    "tar-removes": f"tar -czf /tmp/a.tgz --remove-files {STORE}/user",
    "tar-options": f"export TAR_OPTIONS=--remove-files; tar -czf /tmp/a.tgz {STORE}/user",
    "rsync-removes": f"rsync -a --remove-source-files {STORE}/user/ /tmp/u/",
    "interpreter": f"python3 -c 'print(open(\"{STORE}/user/a.md\").read())'",
    "interpreter-body": f"python3 - <<'EOF'\nprint(open('{STORE}/user/a.md').read())\nEOF",
    "program-with-a-setting": f"LESSOPEN=./x cat {STORE}/user/a.md; less {STORE}/user/a.md",
    "a-function-by-a-readers-name": f"cat() {{ rm $1; }}; cat {STORE}/user/a.md",
}

# Reads that the text alone does not settle: a word it does not set, or a file named like the place.
STORE_NO_SURE_READS: Mapping[str, str] = {
    "words-from-read": f"read -r p < /tmp/list; cat {STORE}/$p",
    "words-from-a-read-loop": f"while read -r p; do cat {STORE}/$p; done < /tmp/list",
    "words-from-xargs": f"ls {STORE} | xargs cat",
    "words-from-a-substitution": f"cat $(ls {STORE}/user/*)",
    "words-from-the-caller": f"cat {STORE}/$X",
    "words-from-the-last-command": f"ls {STORE}; cat $_",
    "glued-to-a-variable": f"cat {STORE}/a$X",
    "set-after": f"cat $D/a.md; D={STORE}",
    "set-twice": f"D={STORE}; D=/tmp; cat $D/a.md",
    "set-on-a-condition": f"false && D={STORE}; cat $D/a.md",
    "set-in-a-subshell": f"(D={STORE}); cat $D/a.md",
    "set-in-the-background": f"D={STORE} & cat $D/a.md",
    "set-in-a-pipe": f"D={STORE} | cat $D/a.md",
    "set-and-read-again": f"D={STORE}; read D < /tmp/a; cat $D/a.md",
    "set-and-looped-over": f"D={STORE}; for D in /tmp /x; do ls $D; done",
    "loop-over-a-substitution": f'for f in $(ls {STORE}); do cat "{STORE}/$f"; done',
    "loop-over-a-variable": f"for f in $X; do cat {STORE}/$f; done",
    "loop-variable-after-the-loop": f"for f in a b; do ls {STORE}; done; cat {STORE}/$f",
    "loop-over-an-option": f"for f in --pre=./x a; do rg $f retry {STORE}; done",
    "loop-word-with-a-blank": f"for f in 'a b' c; do ls {STORE}/$f; done",
    "quoted-loop-word-with-a-blank": f"for f in 'a b' c; do ls \"{STORE}/$f\"; done",
    "loop-word-with-a-brace": f'for f in {STORE}/{{a,b}}; do cat "$f"; done',
    "loop-glob-without-quotes": f"for f in {STORE}/user/*; do cat $f; done",
    "loop-glob-once-without-quotes": f'for f in {STORE}/user/*; do cat "$f"; ls $f; done',
    "loop-glob-that-may-be-an-option": f'for f in *; do cat "$f" {STORE}/a; done',
    "set-to-a-value-with-another-character": f"D=/x@y; cat $D {STORE}/a.md",
    "two-loops-of-one-name": f"for f in a b; do ls {STORE}/$f; done; for f in $X; do ls $f; done",
    "shell-text": f"sh -c 'cat {STORE}/$X'",
    "shell-text-behind-a-wrapper": f"timeout 5 bash -c 'cat {STORE}/$X'",
    "set-to-an-option": f"D=-i; sed -n 1p $D {STORE}/a.md",
    "set-to-several-words": f"D='/x --pre=./y'; rg x $D {STORE}",
    "set-and-indexed": f"D={STORE}; cat $D[1]",
    "a-form-with-braces": f"D={STORE}; cat ${{D:-$X}}/a.md",
    "writes-by-a-variable": f"D=/p/.claude/plugins/x; cat {STORE}/a > $D",
    "tees-by-a-variable": f"D=/p/.claude/plugins/x; cat {STORE}/a | tee $D",
    "no-command": f"<<'EOF'\n{STORE}\nEOF",
    "writes-a-projects-plugins": f"cat {STORE}/a > /p/.claude/plugins/cache/x",
    "writes-a-folder-named-as-the-store": f"cat {STORE}/a > /tmp/coven-memory/a",
    "copies-to-a-folder-named-as-the-store": f"cp {STORE}/a /tmp/coven-memory/a",
    "tees-to-a-folder-named-as-the-store": f"cat {STORE}/a | tee /tmp/coven-memory/a",
    "copies-by-a-variable-to-a-projects-plugins": (
        f"D=/p/.claude/plugins; cat {STORE}/a; cp /tmp/a $D"
    ),
    # Rows of the suite that stay refused, by their names there.
    "write-project-plugins": "echo x > /p/.claude/plugins/cache/x",
    **{
        f"sed-variable-{name}": text
        for name, text in {
            "assigned-after": f"sed -n 1p $CM/x {PLUGINS}/a; CM={PLUGINS}",
            "assigned-on-a-condition": f"false && CM={PLUGINS}; sed -n 1p $CM/x {PLUGINS}/a",
            "assigned-in-a-subshell": f"(CM={PLUGINS}); sed -n 1p $CM/x {PLUGINS}/a",
            "assigned-in-the-background": f"CM={PLUGINS} & sed -n 1p $CM/x {PLUGINS}/a",
            "assigned-in-a-pipe": f"CM={PLUGINS} | sed -n 1p $CM/x {PLUGINS}/a",
            "in-a-subshell-on-two-lines": f"(CM={PLUGINS}\n); sed -n 1p $CM {PLUGINS}/b",
        }.items()
    },
}


@pytest.mark.parametrize("name", PLAIN_READS)
def test_a_text_that_only_reads_may_read_the_store_and_the_plugins(store: Path, name: str) -> None:
    assert_passes(store, PLAIN_READS[name])


@pytest.mark.parametrize("name", STORE_WRITES)
def test_a_text_that_does_more_than_read_the_store_stays_refused(store: Path, name: str) -> None:
    assert_refused(store, STORE_WRITES[name], CANNOT_WRITE)


@pytest.mark.parametrize("name", STORE_NO_SURE_READS)
def test_a_read_of_the_store_the_text_does_not_settle_stays_refused(store: Path, name: str) -> None:
    assert_refused(store, STORE_NO_SURE_READS[name], CANNOT_WRITE)


@pytest.mark.parametrize("name", [*PLAIN_READS, *STORE_WRITES, *STORE_NO_SURE_READS])
def test_a_plain_session_may_read_and_write_the_store(store: Path, name: str) -> None:
    command = {**PLAIN_READS, **STORE_WRITES, **STORE_NO_SURE_READS}[name]
    assert decide(bash(command), store, None) is None


def test_the_gm_reads_the_store_and_sends_no_file_of_it_elsewhere(store: Path) -> None:
    read = PLAIN_READS["cat"]
    assert decide(bash(read), store, "gm") is None
    refusal = decide(bash(f"{read} > /tmp/a.md"), store, "gm")
    assert refusal is not None
    assert f"{CANNOT_WRITE} the memory store" in refusal


def test_a_session_in_the_store_reads_it_and_writes_nothing(store: Path) -> None:
    where = store.name
    assert refusals(store, "cat user/a.md && ls", cwd=where) == dict.fromkeys(HELD_ROLES)
    for command in ("cat /tmp/a > user/a.md", "./x.sh", "git status", "sort -o a a"):
        assert None not in refusals(store, command, cwd=where).values(), command


# --- a quoted search pattern beside a listing of files ---

CANNOT_START = "sessions; ask the GM to start one"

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


# --- harmless, and refused all the same: the guard reads the text of a heredoc beside code ---

# The command, and what its refusal is about. These are no dangerous twins: do not count them as such.
HARMLESS_BUT_REFUSED: Mapping[str, tuple[str, str]] = {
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
}


@pytest.mark.parametrize("name", HARMLESS_BUT_REFUSED)
def test_a_harmless_text_saved_by_a_heredoc_is_still_refused(store: Path, name: str) -> None:
    """A row that passes one day is good news, not a hole."""
    command, reason = HARMLESS_BUT_REFUSED[name]
    assert_refused(store, command, reason)
