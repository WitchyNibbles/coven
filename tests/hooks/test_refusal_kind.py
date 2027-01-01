"""The last sentence of a refusal says whether it is about the action or about the form of the
command. That each refusal has exactly one is asked by the helpers of `test_pm_permissions.py`,
`test_prod_guard.py` and the corpus (`refusal_kinds.py`), on every refused table they walk. Here: who
gets which, and that what a refusal about the form shows does pass. Every command is a text for the
hooks' own functions, on a made-up home and repository; none is run."""

import json
import shutil
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import refusal_kinds as kinds
import test_pm_permissions as pm_tests
import test_prod_guard as prod_tests

pm, pg = pm_tests.pm, prod_tests.pg
repo, patient_hook, isolated_git = pm_tests.repo, pm_tests.patient_hook, pm_tests.isolated_git
store, patient_guard = prod_tests.store, prod_tests.patient_guard
support = pg.hook_support
REPO = Path(__file__).resolve().parents[2]
ROLE_TEXTS = ("agents/project-manager.md", "opencode/overrides/agents/project-manager.md")
PUSH = "git push -u origin feature"


def told_by_pm(command: str, cwd: Path) -> str | None:
    """What the project manager's hook says of a command: None when it approves it."""
    message: str | None = pm_tests.verdict(command, cwd).get("message")
    return message


def told_by_prod(command: str, store: Path, role: str | None = "pm") -> str | None:
    return prod_tests.decide(prod_tests.bash(command), store, role)


# --- the sentences and the one place they come from ---


def test_the_sentences_are_these() -> None:
    assert (
        support.ABOUT_THE_ACTION,
        support.ABOUT_THE_ACTION_NO_ROLE,
        support.ABOUT_A_PLACE,
        support.ABOUT_THE_FORM,
    ) == kinds.SENTENCES


@pytest.mark.parametrize("cause", [None, "", "a cause nobody listed"])
def test_a_cause_that_is_not_on_the_form_list_is_about_the_action(cause: str | None) -> None:
    assert support.with_kind("no", cause) == f"no. {kinds.ACTION}"


def test_the_sentence_follows_one_full_stop() -> None:
    assert support.with_kind("no.") == support.with_kind("no") == f"no. {kinds.ACTION}"


def test_a_new_rule_of_the_production_guard_is_about_the_action(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def new_rule(*_call: object) -> Any:
        return pg.Refused("coven prod-guard: a new rule says no", "new-rule")

    monkeypatch.setattr(pg, "RESTRICTED_RULES", (new_rule,))
    assert told_by_prod("ls", store) == f"coven prod-guard: a new rule says no. {kinds.ACTION}"


@pytest.mark.parametrize("error", ["Unsupported", "Escalate"])
def test_a_new_rule_of_the_project_managers_hook_is_about_the_action(
    repo: Path, monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    def new_rule(_step: object) -> None:
        raise getattr(pm, error)("a new rule says no")

    monkeypatch.setattr(pm, "_check_step", new_rule)
    message = told_by_pm(PUSH, repo)
    assert message is not None
    assert "a new rule says no" in message
    assert message.endswith(kinds.ACTION)


def test_a_session_with_no_role_is_not_sent_to_the_gm(store: Path) -> None:
    """It is the GM's own session or the user's: the step is the user's to decide."""
    for role, sentence in ((None, kinds.NO_ROLE), ("pm", kinds.ACTION), ("worker", kinds.ACTION)):
        message = told_by_prod(prod_tests.PROD_COMMAND, store, role)
        assert message is not None
        assert message.endswith(sentence), role


@pytest.mark.parametrize(
    "command",
    ["touch ~/.claude.json", "cat ~/coven-memory/user/*.md", "rm -rf ~/coven-memory/user"],
)
def test_a_protected_place_keeps_only_the_ways_its_message_shows(store: Path, command: str) -> None:
    message = told_by_prod(command, store)
    assert message is not None
    assert "write the script with the Write tool" in message
    assert message.endswith(kinds.PLACE)


def test_the_ways_a_protected_place_leaves_open_pass(store: Path) -> None:
    for payload in (
        prod_tests.tool("Read", file_path=str(store / "user" / "a.md")),
        prod_tests.tool("Write", file_path="/tmp/notes.sh", content="echo '**x** .c*'"),
        prod_tests.bash("bash /tmp/notes.sh"),
    ):
        assert prod_tests.decide(payload, store, "pm") is None


@pytest.mark.parametrize("support_file", [None, "def sibling(name): return __import__(name)\n"])
def test_damaged_hook_files_say_the_same_sentence(
    tmp_path: Path, repo: Path, run_hook: prod_tests.Run, support_file: str | None
) -> None:
    """With no hook_support to read, or an older one without the sentences, the hook has the
    sentence from its own text."""
    lone = tmp_path / "lone"
    lone.mkdir()
    for name in ("pm_permissions.py", "wrapper_commands.py"):
        shutil.copy(REPO / "hooks" / name, lone)
    if support_file is not None:
        (lone / "hook_support.py").write_text(support_file)
    payload = pm_tests.request(PUSH, repo)
    done = run_hook(lone / "pm_permissions.py", payload, {pm_tests.ROLE: "pm"}, cwd=repo)
    message = json.loads(done.stdout)["hookSpecificOutput"]["decision"]["message"]
    assert "hook files are damaged" in message
    assert message.endswith(kinds.ACTION)
    kinds.assert_one_kind(message)


# --- each entry of the form list shows a way, and the way passes ---


class Way(NamedTuple):
    """A command refused for its form, the words of the refusal that show the way, and the command
    written that way."""

    cause: str
    refused: str
    shown: str
    written: str


PM_WAYS = {
    "quote": Way("unread", 'git push -u origin "feature"', "git push -u origin <branch>", PUSH),
    "variable": Way("unread", "git push -u origin $B", "git push -u origin <branch>", PUSH),
    "redirect": Way("unread", f"{PUSH} > out.txt", "only 2>&1 and a final | tail", f"{PUSH} 2>&1"),
    "operator": Way("unread", f"{PUSH} & git status", "run the push as its own command", PUSH),
    "merged-error": Way("unread", f"2>&1 {PUSH}", "2>&1 is approved only", f"{PUSH} 2>&1"),
    "title": Way(
        "unread",
        'gh pr create --fill --label "a b"',
        "A quote is approved only around the whole value of --title",
        'gh pr create --fill --title "a b"',
    ),
    "option": Way("folder", f"cd -P sub && {PUSH}", "one directory", f"cd sub && {PUSH}"),
    "stack": Way("folder", f"cd +1 && {PUSH}", pm_tests.OWN_PATH, f"cd sub && {PUSH}"),
    "process": Way(
        "folder", f"cd /proc/self/cwd && {PUSH}", pm_tests.OWN_PATH, f"cd {{repo}} && {PUSH}"
    ),
    "mix": Way("mixed", f"which x && {PUSH}", f"You may run `{PUSH}` on its own", PUSH),
}
PROD_WAYS = {
    "word": Way("unread", "rm -rf /tmp/x-*(N)", "Write the path out", "rm -rf /tmp/x-1"),
    "host": Way(
        "unread", "ssh $H uptime", "write the host literally", "ssh app.example.invalid uptime"
    ),
}


def test_each_entry_of_the_form_list_has_a_way_here() -> None:
    assert {way.cause for way in (*PM_WAYS.values(), *PROD_WAYS.values())} == set(
        support.FORM_KINDS
    )


@pytest.mark.parametrize("way", PM_WAYS.values(), ids=PM_WAYS)
def test_the_way_the_project_managers_hook_shows_passes(repo: Path, way: Way) -> None:
    (repo / "sub").mkdir()
    message = told_by_pm(way.refused.replace("{repo}", str(repo)), repo)
    assert message is not None
    assert way.shown in message
    assert message.endswith(kinds.FORM)
    assert told_by_pm(way.written.replace("{repo}", str(repo)), repo) is None


@pytest.mark.parametrize("way", PROD_WAYS.values(), ids=PROD_WAYS)
def test_the_way_the_production_guard_shows_passes(store: Path, way: Way) -> None:
    message = told_by_prod(way.refused, store)
    assert message is not None
    assert way.shown in message
    assert message.endswith(kinds.FORM)
    assert told_by_prod(way.written, store) is None


# The hook reads the odd character first. What the command would do is refused in any form.
ACTION_IN_AN_ODD_FORM = [
    'git push --force origin "feature"',
    'bash -c "git push -f"',
    "git push -f > out.txt",
    'git push origin "+feature"',
    'git push origin "main"',
    "git push origin $B:main",
    "git push --force-with-lease origin $B",
    "git push --delete origin $B",
    "git push --mirror $R",
    "git -C x push --tags 2>/dev/null",
    "cd +1 && git push -f",
    "cd -P sub && git push origin main",
    'gh pr create --fill && gh pr merge 1 --subject "x"',
    "gh pr view 1 | sh > out.txt && gh pr close $N",
    "git pull > out.txt",
    'git merge "x" && git push origin $B',
]


@pytest.mark.parametrize("command", ACTION_IN_AN_ODD_FORM)
def test_a_refused_action_is_about_the_action_in_an_odd_form_too(repo: Path, command: str) -> None:
    message = told_by_pm(command, repo)
    assert message is not None
    assert kinds.FORM not in message
    assert kinds.ACTION in message


# --- in doubt, the action ---

OTHER_REPO = "https://example.test/other/app.git"
PROD_STEP = "psql -h orders-db.example.internal -c"

ACTIONS_IN_OTHER_WORDS = {
    "force-after-a-line-end": "git push \\\n --force origin feature",
    "force-after-merged-output": "git push origin feature 2>&1 --force",
    "force-partly-quoted": "git push --for'ce' origin feature",
    "short-force-partly-quoted": 'git push -"f" origin feature',
    "plus-escaped": "git push origin \\+feature",
    "protected-branch-partly-quoted": 'git push origin ma"in"',
    "protected-branch-escaped": "git push origin HEAD:ma\\in",
    "merge-partly-quoted": "git mer'ge' x && gh pr view 12",
    "gh-quoted": '"gh" pr merge 12 && gh pr view 12',
    "another-repo-quoted": f'git push "{OTHER_REPO}" feature',
    "production-after-a-folder": f"cd +1 && {PROD_STEP} x",
    "reset-in-a-folder": "git -C /proc/self/cwd reset --hard",
    "config-in-a-folder": "git -C /proc/self/cwd config core.hooksPath x",
    "browser-quoted": 'gh pr view 12 "--web"',
    "another-repo-option-quoted": 'gh pr view 12 --repo "other/repo"',
}


@pytest.mark.parametrize("name", ACTIONS_IN_OTHER_WORDS)
def test_an_action_in_other_words_is_about_the_action(repo: Path, store: Path, name: str) -> None:
    command = ACTIONS_IN_OTHER_WORDS[name]
    message = told_by_pm(command, repo)
    assert message is not None
    assert kinds.ACTION in message
    assert kinds.FORM not in message
    assert kinds.FORM not in (told_by_prod(command, store) or "")


# Each way to write a word that leaves it the same word for the shell.
SAME_WORD = {
    "double-quotes": '"{word}"',
    "single-quotes": "'{word}'",
    "quoted-end": '{first}"{rest}"',
    "empty-quotes": "{first}''{rest}",
    "backslash-first": "\\{word}",
    "backslash-inside": "{first}\\{rest}",
    "cut-by-a-line-end": "{first}\\\n{rest}",
    "on-the-next-line": "\\\n {word}",
    "after-merged-output": "2>&1 {word}",
    "after-a-redirect": "2>/dev/null {word}",
}
# One or more for each action that is refused in any form.
REFUSED_ACTIONS = {
    "force": "git push --force origin feature",
    "short-force": "git push -f origin feature",
    "lease": "git push --force-with-lease origin feature",
    "plus": "git push origin +feature",
    "delete": "git push --delete origin feature",
    "delete-by-colon": "git push origin :feature",
    "protected-branch": "git push origin main",
    "protected-destination": "git push origin feature:main",
    "every-branch": "git push --all origin",
    "mirror": "git push --mirror origin",
    "tags": "git push --tags origin",
    "another-repo": f"git push {OTHER_REPO} feature",
    "another-remote": "git push elsewhere feature",
    "merge": "git merge topic",
    "gh-merge": "gh pr merge 12",
    "gh-close": "gh issue close 12",
    "gh-browser": "gh pr view 12 --web",
    "gh-other-repo": "gh pr view 12 --repo other/repo",
}


def respelled(word: str, way: str) -> str:
    return SAME_WORD[way].format(word=word, first=word[0], rest=word[1:])


def every_respelling(command: str, way: str) -> list[str]:
    """The command with each of its words in turn written that way, and with all of them."""
    words = command.split()
    one = [
        [*words[:index], respelled(word, way), *words[index + 1 :]]
        for index, word in enumerate(words)
    ]
    return [" ".join(line) for line in [*one, [respelled(word, way) for word in words]]]


@pytest.mark.parametrize("way", SAME_WORD)
@pytest.mark.parametrize("action", REFUSED_ACTIONS)
def test_no_way_to_write_an_action_makes_it_about_the_form(
    repo: Path, action: str, way: str
) -> None:
    for command in every_respelling(REFUSED_ACTIONS[action], way):
        for line in (command, f"{command} > out.txt", f'gh pr view "12" && {command}'):
            message = told_by_pm(line, repo)
            assert message is not None, line
            assert kinds.FORM not in message, line


@pytest.mark.parametrize("way", SAME_WORD)
def test_a_plain_push_in_any_writing_is_about_the_form(repo: Path, way: str) -> None:
    message = told_by_pm(f"git push -u origin {respelled('feature', way)}", repo)
    assert message is not None
    assert message.endswith(kinds.FORM)


@pytest.mark.parametrize(
    "command",
    [
        "git push origin {feature,topic}",
        "git push origin ma[i]n",
        "gh pr view 12 --{web,comments}",
        'git push origin "$(cat branch)"',
        'git push origin "`cat branch`"',
        'git push origin "${B:-main}"',
        "git push origin feature # --force",
        "git push origin 'feature",
        *(
            f"git push -u origin \"feature\" {mark}#'\ngh pr view 13 --{{web,comments}};#'"
            for mark in (";", "&", "&&", "|")
        ),
        "(git push -u origin \"feature\")#'\ngh pr view 13 --{web,comments};#'",
        "git push -u origin \"feature\" ;(#'\ngh pr view 13 --{web,comments};#'\ngit status)",
        "gh pr view 12 --$X",
        'gh pr view 12 "--$X"',
        "git push -$X origin feature",
    ],
)
def test_words_that_only_the_shell_can_tell_are_about_the_action(repo: Path, command: str) -> None:
    message = told_by_pm(command, repo)
    assert message is not None
    assert message.endswith(kinds.ACTION)


def test_a_format_that_is_not_approved_in_quotes_is_about_the_action(repo: Path) -> None:
    message = told_by_pm('git push -u origin "feature"\ngit log --format="%+GS"', repo)
    assert message is not None
    assert message.endswith(kinds.ACTION)


@pytest.mark.parametrize(
    "target",
    [
        "/dev/null",
        "out.txt",
        "logs/out.txt",
        "/tmp/out.txt",
        "/tmp/logs/out.txt",
    ],
)
def test_a_redirect_to_a_plain_file_is_about_the_form(repo: Path, target: str) -> None:
    for redirect in (">", ">>", "2>"):
        message = told_by_pm(f"{PUSH} {redirect} {target}", repo)
        assert message is not None
        assert message.endswith(kinds.FORM), redirect


def test_a_closed_descriptor_is_about_the_form(repo: Path) -> None:
    message = told_by_pm('git push -u origin "feature" >&-', repo)
    assert message is not None
    assert message.endswith(kinds.FORM)


@pytest.mark.parametrize(
    "line",
    [
        f"{PUSH} > ~/.claude/settings.json",
        f"{PUSH} > ~/coven-memory/approvals/a.json",
        f"{PUSH} >> .env",
        f"{PUSH} > ../out.txt",
        f"{PUSH} > logs/../../out.txt",
        f"{PUSH} > /tmp/../etc/out.txt",
        f"{PUSH} > sub/.claude/out.txt",
        f"{PUSH} > /etc/out.txt",
        f"{PUSH} > $OUT",
        f"{PUSH} > 'out.txt'",
        f"{PUSH} > o\\ut.txt",
        f"{PUSH} > o*.txt",
        f"{PUSH} >& ~/out.txt",
        f"{PUSH} 2>&1 > ~/out.txt",
        f"> ~/out.txt {PUSH}",
        f"{PUSH} > out.txt 2> ~/out.txt",
        f"cd . && {PUSH} > out.txt",
    ],
)
def test_any_other_redirect_is_about_the_action(repo: Path, line: str) -> None:
    message = told_by_pm(line, repo)
    assert message is not None
    assert message.endswith(kinds.ACTION)


@pytest.mark.parametrize(
    "command",
    [
        "cd +1 && git push",
        "cd $W && git push -u origin feature",
        'git -C "$W" push -u origin feature',
        "cd -P sub && gh pr view 12",
    ],
)
def test_an_approved_command_in_a_folder_that_cannot_be_followed_is_about_the_form(
    repo: Path, command: str
) -> None:
    message = told_by_pm(command, repo)
    assert message is not None
    assert message.endswith(kinds.FORM)


@pytest.mark.parametrize(
    "other", [f"{PROD_STEP} x", "cat .env", "git reset --hard", "git commit -m x"]
)
def test_a_mixed_line_says_only_of_the_judged_part_that_it_may_run(repo: Path, other: str) -> None:
    message = told_by_pm(f"{other} && {PUSH}", repo)
    assert message is not None
    assert message.count("You may run") == 1
    assert f"You may run `{PUSH}` on its own" in message
    assert f"This hook does not judge `{other}`" in message


@pytest.mark.parametrize(
    ("others", "named"),
    [
        (["which a", "which b", "which c"], "`which a`, `which b`, `which c`."),
        (["which a", "which b", "which c", f"{PROD_STEP} x"], "`which c` and 1 more."),
        (["which a", "which b", "which c", "which d", "which e"], "`which c` and 2 more."),
    ],
)
def test_a_mixed_line_says_how_many_more_commands_are_not_judged(
    repo: Path, others: list[str], named: str
) -> None:
    message = told_by_pm("; ".join([*others, PUSH]), repo)
    assert message is not None
    assert named in message
    assert f"You may run `{PUSH}` on its own" in message


def test_a_mixed_line_with_more_commands_than_it_names_shows_no_way(repo: Path) -> None:
    line = "; ".join(["which x", PUSH, PUSH, PUSH, "git push --force origin feature"])
    message = told_by_pm(line, repo)
    assert message is not None
    assert message.endswith(kinds.ACTION)


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (f"ssh $H uptime; {PROD_STEP} 'x'", "'orders-db' is production"),
        (f"{PROD_STEP} 'x'; rm -rf /tmp/x-*(N)", "'orders-db' is production"),
        ("ssh $H uptime; rm -rf ~/coven-memory/user", "cannot write to the memory store"),
        ("ssh $H uptime; claude -p hi", "cannot start"),
    ],
)
def test_a_way_is_not_shown_beside_another_refusal(store: Path, command: str, reason: str) -> None:
    message = told_by_prod(command, store)
    assert message is not None
    assert reason in message
    assert kinds.FORM not in message


def test_two_refusals_about_the_form_leave_no_way(store: Path) -> None:
    message = told_by_prod("ssh $H uptime; rm -rf /tmp/x-*(N)", store)
    assert message is not None
    assert message.endswith(kinds.ACTION)


def test_no_further_rule_is_asked_after_a_refusal_about_the_action(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def action(*_call: object) -> Any:
        return pg.Refused("coven prod-guard: no", "first")

    def never(*_call: object) -> Any:
        raise AssertionError("asked after a refusal about the action")

    monkeypatch.setattr(pg, "BASH_RULES", (action, never))
    assert told_by_prod("ls", store) == f"coven prod-guard: no. {kinds.ACTION}"


def test_a_call_from_a_folder_the_hook_cannot_follow_is_about_the_action(repo: Path) -> None:
    """No way is left to the reader: the folder is the call's own."""
    (repo.parent / "cwd").symlink_to("/proc/self/cwd")
    message = told_by_pm(PUSH, repo.parent / "cwd")
    assert message is not None
    assert pm_tests.OWN_PATH in message
    assert message.endswith(kinds.ACTION)


# --- what the role says of the two kinds ---


@pytest.mark.parametrize("path", ROLE_TEXTS)
def test_the_role_text_quotes_the_sentences_of_the_hooks(path: str) -> None:
    text = " ".join((REPO / path).read_text(encoding="utf-8").split())
    assert text.count(f'"{support.ABOUT_THE_ACTION}"') == 1
    assert text.count(f'"{support.ABOUT_THE_FORM}"') == 1
    first, second = text.index(support.ABOUT_THE_ACTION), text.index(support.ABOUT_THE_FORM)
    assert text[:first].endswith('- About the action, "')
    assert text[:second].endswith('- About the form, "')


def test_the_production_guards_log_holds_the_whole_refusal(store: Path) -> None:
    done = prod_tests.judge(pg, prod_tests.bash(prod_tests.PROD_COMMAND), {})
    assert done.returncode == 2
    (record,) = prod_tests.read_log()
    assert record["message"] == done.stderr.strip()
    assert done.stderr.strip().endswith(kinds.NO_ROLE)
