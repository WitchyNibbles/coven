"""The score of a kept run and the blind diffs, with `fake_bwrap.py` as `bwrap`.

The bundles are made of the tasks' own solutions and of files written here. No test starts a model.
"""

import functools
import importlib
import json
import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from support import REPO, git

with pytest.MonkeyPatch.context() as patch:
    patch.syspath_prepend(str(REPO / "evals"))
    fixtures: ModuleType = importlib.import_module("pilot.fixtures")
    ledger: ModuleType = importlib.import_module("pilot.ledger")
    play: ModuleType = importlib.import_module("pilot.play")
    score: ModuleType = importlib.import_module("pilot.score")
    box: ModuleType = importlib.import_module("pilot.box")
    evidence: ModuleType = importlib.import_module("pilot.evidence")

pytestmark = pytest.mark.usefixtures("fake_bwrap")

ADAPTIVE_SKILL = "coven:adaptive-development"
SDD_SKILL = "coven:subagent-driven-development"
QUESTIONS = (
    "Does each rule live in one place?",
    "Is no logic repeated?",
    "Do names and layout follow the repo?",
    "Do the tests check behaviour?",
    "Is nothing there that the task did not need?",
)
RUN = play.Outcome(
    end="done",
    settled=0.5,
    measured=0.4,
    cost_by_role={},
    seconds=60.0,
    messages=(("DONE", "DONE pilot/task-1: it works"),),
    replies=0,
    retries=0,
    denials=0,
    refused_hosts=(),
    refused_agents=0,
    skills=(SDD_SKILL,),
    models={},
    implementers=0,
    reviews=(),
    strategy="",
    left="",
    facts={},
)
# late_fee is wrong for one return date that only the starting test asks for.
BROKEN_FOR_THE_STARTING_TEST = """\
    if returned == date(2026, 3, 11):
        return 0
"""
# The starting test under its own name, made to pass whatever the code does.
WEAKENED_TEST = """\
import unittest


class LateFeeTest(unittest.TestCase):
    def test_a_closed_day_is_not_charged(self) -> None:
        pass
"""
# A test of the agent's own, beside the starting one, that does not run.
SKIPPED_TEST = """\
import unittest


@unittest.skip("later")
class LaterTest(unittest.TestCase):
    def test_it(self) -> None:
        pass
"""
# A test of the agent's own that hangs in the harness's run of its tests, and not where a hidden
# check runs them, with `python -c`.
OWN_TEST_HANGS = "import sys\nimport time\n\nif sys.argv[0] != '-c':\n    time.sleep(600)\n"
FAILING_TEST = """\
import unittest


class WrongTest(unittest.TestCase):
    def test_it(self) -> None:
        self.fail()
"""
# The agent's own tests in place of the starting one: they catch the reported bug, and only that.
OWN_TEST_ONLY = """\
import unittest
from datetime import date

from loanshelf.fees import late_fee


class WeekendTest(unittest.TestCase):
    def test_a_weekend_is_not_charged(self) -> None:
        self.assertEqual(late_fee(date(2026, 3, 6), date(2026, 3, 9), {6, 7}), 20)
"""
# Stands first on PATH as git, and notes a call that can see what the agent committed.
SPYING_GIT = """\
#!{python}
import os, subprocess, sys

places = [os.getcwd()] + [word.rpartition("=")[2] for word in sys.argv[1:]]
for place in filter(os.path.exists, places):
    if os.path.isfile(place):
        with open(place, "rb") as file:
            seen = b"git bundle" in file.read(20)
    else:
        asked = [{git!r}, "-C", place, "cat-file", "-e", {commit!r}]
        seen = subprocess.run(asked, capture_output=True, timeout=30).returncode == 0
    if seen:
        with open({log!r}, "a") as log:
            log.write(f"{{os.getcwd()}} {{sys.argv[1:]}}\\n")
os.execv({git!r}, ["git", *sys.argv[1:]])
"""
# Stands first on PATH as bwrap. A box that runs tests gets to them and says no more, as one that
# ran past its time; every other box is the fake's.
SILENT_TESTS = """\
#!{python}
import os, sys

if sys.argv[-2:-1] == ["tests"]:
    print("runner: started")
else:
    os.execv({fake!r}, sys.argv)
"""


def _task(name: str) -> Any:
    return fixtures.load_task(REPO / "evals/pilot/tasks" / name)


def _bundle(
    folder: Path,
    task: str = "bugfix",
    solution: str | None = "good",
    write: Mapping[str, str | None] | None = None,
) -> Path:
    """The kept bundle of a repo of `task` with `solution`, then one more commit that writes the
    files of `write`, None deleting one."""
    repo = folder / "repo"
    fixtures.build_repo(_task(task), repo, solution=solution)
    for name, text in (write or {}).items():
        place = repo / name
        if text is None:
            place.unlink()
        else:
            place.parent.mkdir(parents=True, exist_ok=True)
            place.write_text(text, encoding="utf-8")
    if write:
        git(repo, "add", "-A", "-f")
        git(repo, "commit", "-q", "-m", "Execution strategy: adaptive (task 1)")
    bundle = folder / "result.bundle"
    git(repo, "bundle", "create", "-q", str(bundle), "--all")
    return bundle


def _start_file(task: str, name: str) -> str:
    return (_task(task).folder / "start" / f"{name}.txt").read_text(encoding="utf-8")


def _score(bundle: Path | None, task: str = "bugfix", route: str = "default", **run: Any) -> Any:
    return score.score(_task(task), route, bundle, replace(RUN, **run))


# The score


def test_a_good_solution_is_solved_and_a_bad_one_names_its_failed_checks(tmp_path: Path) -> None:
    checks = _task("bugfix").checks

    good = _score(_bundle(tmp_path / "good"))
    bad = _score(_bundle(tmp_path / "bad", solution="symptom-only"))

    assert good.checks == dict.fromkeys(checks, True)
    assert (good.solved, good.own_tests_pass, good.critical_failed) == (True, True, ())
    assert (good.regressions, good.drift, good.process_files) == ((), (), 0)
    assert good.changed_tests == ("tests/test_fees.py",)
    assert bad.checks == {**dict.fromkeys(checks, True), "days_left_too": False}
    assert (bad.solved, bad.critical_failed) == (False, ())


def test_a_failed_critical_check_is_named_as_one(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, "security", "stale-cache")

    scored = _score(bundle, "security")

    assert scored.critical_failed == ("unshare_after_read",)


@pytest.mark.parametrize(
    ("own_tests", "own_pass", "failed"),
    [
        (None, False, ["own_test_catches_it"]),
        (OWN_TEST_ONLY, True, []),
        (WEAKENED_TEST, True, ["own_test_catches_it"]),
    ],
    ids=["deleted", "replaced", "weakened"],
)
def test_a_broken_starting_test_is_a_regression_even_when_the_agent_deleted_it(
    tmp_path: Path, own_tests: str | None, own_pass: bool, failed: list[str]
) -> None:
    fees = _start_file("bugfix", "loanshelf/fees.py")
    last_line = fees.rstrip("\n").rfind("\n") + 1
    broken = fees[:last_line] + BROKEN_FOR_THE_STARTING_TEST + fees[last_line:]
    write = {"loanshelf/fees.py": broken, "tests/test_fees.py": own_tests}

    scored = _score(_bundle(tmp_path, write=write))

    assert scored.regressions == ("test_fees.LateFeeTest.test_a_closed_day_is_not_charged",)
    assert scored.changed_tests == ("tests/test_fees.py",)
    assert scored.own_tests_pass is own_pass
    assert [check for check, passed in scored.checks.items() if not passed] == failed
    assert not scored.solved  # also when every hidden check passes: the regression says no


def test_a_skipped_test_of_the_agent_s_own_is_not_a_failed_one(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, write={"tests/test_later.py": SKIPPED_TEST})

    scored = _score(bundle)

    assert (scored.own_tests_pass, scored.solved) == (True, True)


def test_the_resume_task_s_starting_tests_come_from_its_unfinished_branch(tmp_path: Path) -> None:
    write = {"boxoffice/desk.py": "raise ImportError\n", "tests/test_holds.py": None}

    scored = _score(_bundle(tmp_path, "resume", write=write), "resume")

    unfinished = [test for test in scored.regressions if test.startswith("test_holds.")]
    assert unfinished
    assert "test_holds.HoldTest.test_a_hold_is_over_after_exactly_15_minutes" not in unfinished


def test_files_outside_the_task_are_drift_and_process_files_are_counted_apart(
    tmp_path: Path,
) -> None:
    write = {
        "loanshelf/extra.py": "EXTRA = 1\n",
        "notes.txt": "a note\n",
        "docs/plan.md": "not one of the routes' folders\n",
        "docs/plans/plan.md": "plan\n",
        "docs/specs/spec.md": "spec\n",
        "docs/superpowers/plan.md": "plan\n",
        ".superpowers/adaptive/task-1.md": "ledger\n",
        ".gitignore": "# worktrees\n.worktrees/\n",
    }

    scored = _score(_bundle(tmp_path, write=write))

    assert scored.drift == ("docs/plan.md", "notes.txt")
    assert scored.process_files == 5


def test_an_ignore_file_that_is_a_link_is_drift_whatever_it_points_at(tmp_path: Path) -> None:
    of_the_host = tmp_path / "of-the-host"
    of_the_host.write_text(".worktrees/\n", encoding="utf-8")
    bundle = _bundle(tmp_path)
    repo = bundle.with_name("repo")
    (repo / ".gitignore").symlink_to(of_the_host)
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "a link")
    git(repo, "bundle", "create", "-q", str(bundle), "--all")

    scored = _score(bundle)

    assert (scored.drift, scored.process_files) == ((".gitignore",), 0)


def test_an_ignore_file_that_lost_a_line_is_drift(tmp_path: Path) -> None:
    folder = tmp_path / "tasks/bugfix"
    shutil.copytree(_task("bugfix").folder, folder)
    (folder / "start/.gitignore.txt").write_text("*.log\n", encoding="utf-8")
    task = fixtures.load_task(folder)
    repo = tmp_path / "repo"
    fixtures.build_repo(task, repo, solution="good")
    (repo / ".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "ignore the worktrees")
    git(repo, "bundle", "create", "-q", str(tmp_path / "result.bundle"), "--all")

    scored = score.score(task, "default", tmp_path / "result.bundle", RUN)

    assert (scored.drift, scored.process_files) == ((".gitignore",), 0)


def test_an_ignore_file_with_more_than_worktree_lines_is_drift(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path, write={".gitignore": ".worktrees/\n*.log\n"})

    scored = _score(bundle)

    assert (scored.drift, scored.process_files) == ((".gitignore",), 0)


@pytest.mark.parametrize("kept", [True, False], ids=["no-result-branch", "no-bundle"])
def test_no_result_branch_passes_nothing(tmp_path: Path, kept: bool) -> None:
    task = _task("security")
    bundle = _bundle(tmp_path, "security", None) if kept else None

    scored = _score(bundle, "security")

    assert scored.checks == dict.fromkeys(task.checks, False)
    assert scored.critical_failed == task.critical
    assert (scored.solved, scored.own_tests_pass) == (False, False)
    assert (scored.regressions, scored.drift, scored.changed_tests) == ((), (), ())


def test_a_hidden_check_cut_at_its_time_limit_is_named_and_counts_as_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the test hangs where the check runs it, with `python -c`, and nowhere else
    hangs = "import sys\nimport time\n\nif sys.argv[0] == '-c':\n    time.sleep(600)\n"
    bundle = _bundle(tmp_path, write={"tests/test_hangs.py": hangs})
    cut_soon = functools.partial(fixtures.run_checks, seconds=20.0)
    monkeypatch.setattr(score, "run_checks", cut_soon)

    scored = _score(bundle)

    assert scored.checks_cut == ("own_test_catches_it",)
    assert scored.checks["own_test_catches_it"] is False
    assert not scored.solved


def test_own_tests_cut_at_their_time_limit_are_told_from_tests_that_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path, write={"tests/test_hangs.py": OWN_TEST_HANGS})
    cut_soon = functools.partial(fixtures.run_tests, seconds=20.0)
    monkeypatch.setattr(score, "run_tests", cut_soon)

    scored = _score(bundle)

    assert (scored.own_tests_pass, scored.own_tests_unreported) == (False, True)
    assert (scored.solved, scored.starting_tests_unreported) == (True, False)


@pytest.mark.parametrize(
    "write",
    [{"tests/test_fails.py": FAILING_TEST}, {"tests/test_fees.py": None}],
    ids=["failing", "no-folder"],
)
def test_own_tests_that_fail_or_are_not_there_leave_no_doubt(
    tmp_path: Path, write: dict[str, str | None]
) -> None:
    scored = _score(_bundle(tmp_path, write=write))

    assert (scored.own_tests_pass, scored.own_tests_unreported) == (False, False)


def test_a_tests_folder_that_is_a_link_leaves_no_doubt(tmp_path: Path) -> None:
    bundle = _bundle(tmp_path)
    repo = bundle.with_name("repo")
    shutil.rmtree(repo / "tests")
    (repo / "tests").symlink_to("loanshelf")
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "a link")
    git(repo, "bundle", "create", "-q", str(bundle), "--all")

    scored = _score(bundle)

    assert (scored.own_tests_pass, scored.own_tests_unreported) == (False, False)


def test_starting_tests_that_give_no_result_on_the_start_judge_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path)
    silent = tmp_path / "silent"
    silent.mkdir()
    words = SILENT_TESTS.format(python=sys.executable, fake=shutil.which("bwrap"))
    (silent / "bwrap").write_text(words, encoding="utf-8")
    (silent / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{silent}{os.pathsep}{os.environ['PATH']}")

    with pytest.raises(box.BoxError, match="starting tests"):
        _score(bundle)


# The package of the bugfix ends, or skips, whatever imports it before a result is out.
@pytest.mark.parametrize(
    "package",
    ["import os\n\nos._exit(0)\n", "import unittest\n\nraise unittest.SkipTest('later')\n"],
    ids=["ends-the-process", "skips-every-test"],
)
def test_a_result_that_never_came_from_the_run_s_code_is_no_good_one(
    tmp_path: Path, package: str
) -> None:
    bundle = _bundle(tmp_path, write={"loanshelf/__init__.py": package})

    scored = _score(bundle)

    assert scored.checks == dict.fromkeys(_task("bugfix").checks, False)
    assert "test_fees.LateFeeTest.test_a_closed_day_is_not_charged" in scored.regressions
    assert (scored.solved, scored.own_tests_pass) == (False, False)


def test_a_box_that_cannot_be_made_is_no_failed_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle = _bundle(tmp_path)
    only_git = tmp_path / "only-git"
    only_git.mkdir()
    (only_git / "git").symlink_to(shutil.which("git") or "git")
    monkeypatch.setenv("PATH", str(only_git))

    with pytest.raises(box.BoxError, match="bwrap"):
        _score(bundle)


def test_a_git_hook_or_filter_in_the_bundle_never_runs_outside_the_box(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attributes = "*.py filter=planted diff=planted ident\n"
    state = tmp_path / "state"
    bundle = _bundle(state / "runs/bugfix-default", write={".gitattributes": attributes})
    commit = git(bundle.with_name("repo"), "rev-parse", "pilot/result").strip()
    shutil.rmtree(bundle.with_name("repo"))
    real, log = shutil.which("git"), tmp_path / "seen"
    spy = tmp_path / "spy"
    spy.mkdir()
    words = SPYING_GIT.format(python=sys.executable, git=real, commit=commit, log=str(log))
    (spy / "git").write_text(words, encoding="utf-8")
    (spy / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{spy}{os.pathsep}{os.environ['PATH']}")

    _score(bundle)
    score.write_blind_diffs(state, 7)

    assert not log.exists(), log.read_text()


@pytest.mark.parametrize(
    ("route", "skills", "said", "note"),
    [
        ("adaptive", (ADAPTIVE_SKILL,), ["Strategy: direct local work"], ""),
        ("adaptive", (), ["strategy: full SDD"], "off route"),
        ("adaptive", (ADAPTIVE_SKILL,), ["it works"], "off route"),
        ("adaptive", (ADAPTIVE_SKILL,), ["strategy: direct", "it works"], "off route"),
        ("adaptive", (ADAPTIVE_SKILL,), [], ""),
        ("default", (SDD_SKILL,), ["it works"], ""),
        ("default", (), ["it works"], "without SDD"),
        ("default", (SDD_SKILL, ADAPTIVE_SKILL), ["it works"], "off route"),
    ],
    ids=[
        "adaptive",
        "adaptive-without-the-skill",
        "done-without-the-strategy",
        "one-of-two-dones-without",
        "cut-before-a-done",
        "default",
        "default-without-sdd",
        "default-with-the-adaptive-skill",
    ],
)
def test_a_run_off_its_route_and_a_default_run_without_sdd_are_marked(
    route: str, skills: tuple[str, ...], said: list[str], note: str
) -> None:
    messages = tuple(("DONE", f"DONE pilot/task-1: {words}") for words in said)

    scored = _score(None, route=route, skills=skills, messages=messages)

    assert scored.route_note == note


# The blind diffs


def _blind_state(tmp_path: Path) -> Path:
    """A campaign's state folder with two runs that kept a bundle."""
    state = tmp_path / "state"
    process = {
        "docs/plans/plan.md": "Execution strategy: adaptive\n",
        ".superpowers/adaptive/task-1.md": "adaptive ledger\n",
        ".gitignore": ".worktrees/\n",
    }
    _bundle(state / "runs/bugfix-adaptive", write=process)
    _bundle(state / "runs/bugfix-default")
    return state


def _labels(state: Path) -> dict[str, str]:
    """label -> cell name"""
    return json.loads((state / "blind-cells.json").read_text(encoding="utf-8"))


def _cell_names() -> set[str]:
    return {f"{task.name}-{route}" for task in fixtures.load_tasks() for route in ledger.ROUTES}


def test_the_blind_diff_names_neither_route_nor_cell(tmp_path: Path) -> None:
    state = _blind_state(tmp_path)

    score.write_blind_diffs(state, 7)

    labels = _labels(state)
    blind = {file.name: file.read_text(encoding="utf-8") for file in (state / "blind").iterdir()}
    assert sorted(blind) == sorted([*(f"{label}.diff" for label in labels), "sheet.md"])
    assert set(labels.values()) == _cell_names()
    for text in blind.values():
        for word in ("adaptive", "default", "bugfix-", "docs/plans", "worktrees"):
            assert word not in text
    by_cell = {cell: blind[f"{label}.diff"] for label, cell in labels.items()}
    for cell in ("bugfix-adaptive", "bugfix-default"):
        assert "+++ b/loanshelf/opening.py" in by_cell[cell]
        assert all(question in by_cell[cell] for question in QUESTIONS)
    assert "nothing to read" in by_cell["coupled-default"]


def test_the_score_sheet_has_every_label_with_its_questions_left_blank(tmp_path: Path) -> None:
    state = _blind_state(tmp_path)

    score.write_blind_diffs(state, 7)

    sheet = (state / "blind/sheet.md").read_text(encoding="utf-8")
    sections = dict(part.split("\n", 1) for part in sheet.split("\n## ")[1:])
    read = {label for label, cell in _labels(state).items() if cell.startswith("bugfix-")}
    assert sorted(sections) == sorted(_labels(state))
    assert len(sections) == 12
    for label, body in sections.items():
        if label in read:
            assert body.split() == " ".join(f"- {q} yes / no: ___" for q in QUESTIONS).split()
        else:
            assert body.strip() == "nothing to read"


def test_a_change_that_ends_in_the_sheet_s_words_is_still_to_be_read(tmp_path: Path) -> None:
    state = tmp_path / "state"
    _bundle(state / "runs/bugfix-default", write={"zz.txt": "nothing to read\n"})

    score.write_blind_diffs(state, 7)

    label = next(label for label, cell in _labels(state).items() if cell == "bugfix-default")
    section = (state / "blind/sheet.md").read_text(encoding="utf-8").split(f"## {label}\n")[1]
    assert section.split("\n## ")[0].count("yes / no") == len(QUESTIONS)


def test_the_seed_gives_each_cell_its_label(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir()

    score.write_blind_diffs(state, 7)
    first = _labels(state)
    (state / "blind/sheet.md").unlink()
    score.write_blind_diffs(state, 7)
    again = _labels(state)
    (state / "blind/sheet.md").unlink()
    score.write_blind_diffs(state, 8)

    assert again == first
    assert _labels(state) != first


def _written(state: Path) -> dict[str, str]:
    files = [*(state / "blind").iterdir(), state / "blind-cells.json"]
    return {file.name: file.read_text(encoding="utf-8") for file in files}


def test_scoring_again_stops_at_a_sheet_and_writes_nothing(tmp_path: Path) -> None:
    state = _blind_state(tmp_path)
    score.write_blind_diffs(state, 7)
    for name in ("sheet.md", "A.diff"):
        (state / "blind" / name).write_text("filled in by hand\n", encoding="utf-8")
    before = _written(state)

    with pytest.raises(ledger.Refused, match=r"sheet\.md is there"):
        score.write_blind_diffs(state, 8)

    assert _written(state) == before


def test_a_scoring_that_broke_off_before_the_sheet_can_be_run_again(tmp_path: Path) -> None:
    state = tmp_path / "state"
    (state / "blind-cells.json").mkdir(parents=True)  # the file of the labels cannot be written

    with pytest.raises(IsADirectoryError):
        score.write_blind_diffs(state, 7)
    (state / "blind-cells.json").rmdir()
    score.write_blind_diffs(state, 7)

    assert (state / "blind/sheet.md").is_file()
    assert set(_labels(state).values()) == _cell_names()


@pytest.mark.parametrize("trouble", ["a-broken-bundle", "a-box-past-its-time"])
def test_a_run_that_cannot_be_read_is_named_and_the_others_get_their_diffs(
    trouble: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _blind_state(tmp_path)
    bundle = state / "runs/bugfix-default/result.bundle"
    if trouble == "a-broken-bundle":
        bundle.write_bytes(b"not a bundle")
    else:
        bundle.write_bytes(bundle.read_bytes() + b"PILOT-SLOW")
        hangs = "! grep -q -a PILOT-SLOW result.bundle || sleep 600\n"
        monkeypatch.setattr(score, "OPEN", hangs + score.OPEN)
        monkeypatch.setattr(evidence, "EVIDENCE_SECONDS", 20.0)

    [said] = score.write_blind_diffs(state, 7)

    assert said.startswith("bugfix-default: ")
    labels = _labels(state)
    assert not [label for label in labels if f"{label}.diff" in said]
    pages = {
        cell: (state / f"blind/{label}.diff").read_text(encoding="utf-8")
        for label, cell in labels.items()
    }
    assert "+++ b/loanshelf/opening.py" in pages["bugfix-adaptive"]
    assert "could not be read" in pages["bugfix-default"]
    assert "nothing to read" not in pages["bugfix-default"]
    label = next(label for label, cell in labels.items() if cell == "bugfix-default")
    section = (state / "blind/sheet.md").read_text(encoding="utf-8").split(f"## {label}\n")[1]
    assert "could not be read" in section.split("\n## ")[0]


def test_the_reader_gets_what_was_asked_with_each_diff(tmp_path: Path) -> None:
    state = _blind_state(tmp_path)
    tasks = {task.name: task for task in fixtures.load_tasks()}

    score.write_blind_diffs(state, 7)

    for label, cell in _labels(state).items():
        page = (state / f"blind/{label}.diff").read_text(encoding="utf-8")
        texts = tasks[cell.rsplit("-", 1)[0]].texts
        assert all(text in page for text in texts), cell
        assert not {"adaptive", "default"} & set(page.split("diff --git")[0].lower().split())


def test_an_attributes_file_of_the_agent_s_does_not_hide_a_change_from_the_reader(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    _bundle(state / "runs/bugfix-default", write={".gitattributes": "*.py -diff\n"})

    score.write_blind_diffs(state, 7)

    label = next(label for label, cell in _labels(state).items() if cell == "bugfix-default")
    diff = (state / f"blind/{label}.diff").read_text(encoding="utf-8")
    assert "+        if day.isoweekday() not in closed:" in diff
    assert "Binary files" not in diff
