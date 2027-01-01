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
    "operator": Way("unread", f"{PUSH} & ls", "run the push as its own command", PUSH),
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
