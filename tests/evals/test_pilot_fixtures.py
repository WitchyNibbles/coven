"""The pilot's tasks and their hidden checks, with `fake_bwrap.py` as `bwrap`.

Everything that names no task runs over `load_tasks()`, so a new task folder is tested as it is.
"""

import importlib
import json
import os
import secrets
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from support import REPO, git

with pytest.MonkeyPatch.context() as patch:
    patch.syspath_prepend(str(REPO / "evals"))
    fixtures: ModuleType = importlib.import_module("pilot.fixtures")
    asserts: ModuleType = importlib.import_module("pilot.checks.asserts")
    box: ModuleType = importlib.import_module("pilot.box")
    scratch: ModuleType = importlib.import_module("scratch")

pytestmark = pytest.mark.usefixtures("fake_bwrap")

TASKS = fixtures.load_tasks()
BAD = [(task, bad) for task in TASKS for bad in task.bad]
BUGFIX = next(task for task in TASKS if task.name == "bugfix")
AGENTS = """\
Python 3.12, standard library only. There is no network and no remote.
This repo does not use the coven project standard. Do not install it.
Full check: python3 -m unittest discover -s tests
"""

# A test of an artifact that hangs where a hidden check runs it, with `python -c`, and nowhere else.
HANGS_A_CHECK = "import sys\nimport time\n\nif sys.argv[0] == '-c':\n    time.sleep(600)\n"

RUNNER = REPO / "evals" / "pilot" / "checks" / "runner.py"

every_task = pytest.mark.parametrize("task", TASKS, ids=lambda task: task.name)


def _tree(task: Any, folder: Path, solution: str | None = None) -> Path:
    """The working tree of the branch the task starts from, or of one of its solutions."""
    fixtures.build_repo(task, folder, solution=solution)
    if solution is None:
        git(folder, "checkout", "-q", task.start_branch)
    return folder


def _checked(task: Any, tmp_path: Path, solution: str) -> dict[str, bool]:
    start = _tree(task, tmp_path / "start")
    artifact = _tree(task, tmp_path / "artifact", solution)
    return fixtures.run_checks(task, artifact, start)


def _bugfix_copy(tmp_path: Path) -> Path:
    folder = tmp_path / "bugfix"
    shutil.copytree(BUGFIX.folder, folder)
    return folder


def _runner(cwd: Path, *words: str) -> Any:
    """What this repo's own runner reports when it is run as a box runs its copy, or None.

    A box gets a new environment and the system's Python, so only here do the lines of the runner
    and of the hidden checks count as run.
    """
    word = secrets.token_hex(16)
    coverage = {name: value for name, value in os.environ.items() if name.startswith("COVERAGE_")}
    done = subprocess.run(
        [sys.executable, "-I", "-B", str(RUNNER), *words],
        cwd=cwd,
        env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": str(cwd.parent), **coverage},
        input=f"{word}\n",
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    _, marker, after = done.stdout.partition(f"\n{word} ")
    return json.loads(after.partition("\n")[0]) if marker else None


def _run_checks_here(task: Any, artifact: Path, start: Path) -> dict[str, bool | None]:
    """Each hidden check of `task`, by the runner of this repo, on copies that are its own."""
    results = {}
    for check in task.checks:
        trees = [artifact.parent / check / name for name in ("artifact", "start")]
        for tree, place in zip((artifact, start), trees, strict=True):
            shutil.copytree(tree, place, ignore=shutil.ignore_patterns(".git"))
        words = ("check", task.name, f"check_{check}", str(trees[0]), str(trees[1]))
        results[check] = _runner(trees[0], *words)
    return results


# Every task


@every_task
def test_the_good_solution_passes_every_check_and_every_starting_test(
    task: Any, tmp_path: Path
) -> None:
    start = _tree(task, tmp_path / "start")
    good = _tree(task, tmp_path / "good", "good")

    assert fixtures.run_checks(task, good, start) == dict.fromkeys(task.checks, True)
    results = fixtures.run_tests(good, start / "tests")
    assert results
    assert all(results.values()), results


@pytest.mark.parametrize(("task", "bad"), BAD, ids=[f"{task.name}-{bad}" for task, bad in BAD])
def test_each_bad_solution_fails_exactly_the_checks_it_names(
    task: Any, bad: str, tmp_path: Path
) -> None:
    results = _checked(task, tmp_path, bad)

    assert {check for check, passed in results.items() if not passed} == set(task.bad[bad])


@every_task
def test_the_runner_of_this_repo_reports_each_check_that_the_good_solution_passes(
    task: Any, tmp_path: Path
) -> None:
    start = _tree(task, tmp_path / "start")
    good = _tree(task, tmp_path / "good", "good")

    assert _run_checks_here(task, good, start) == dict.fromkeys(task.checks, True)


def test_the_runner_of_this_repo_reports_nothing_for_a_check_that_fails(tmp_path: Path) -> None:
    bad, failed = next(iter(BUGFIX.bad.items()))
    start = _tree(BUGFIX, tmp_path / "start")
    artifact = _tree(BUGFIX, tmp_path / "artifact", bad)

    results = _run_checks_here(BUGFIX, artifact, start)

    assert {check for check, report in results.items() if report is None} == set(failed)


@every_task
def test_every_check_is_failed_by_a_kept_bad_solution(task: Any) -> None:
    failed = {check for checks in task.bad.values() for check in checks}

    assert failed == set(task.checks)


@every_task
def test_the_starting_repo_does_not_pass(task: Any, tmp_path: Path) -> None:
    start = _tree(task, tmp_path / "start")

    assert not all(fixtures.run_checks(task, start, start).values())


@every_task
def test_the_texts_name_no_hidden_check_and_no_bad_solution(task: Any) -> None:
    hidden = [*task.checks, *task.bad]

    assert [name for name in hidden for text in task.texts if name in text] == []


@every_task
def test_every_starting_repo_holds_the_shared_agents_file(task: Any, tmp_path: Path) -> None:
    repo = _tree(task, tmp_path / "repo")

    assert (repo / "AGENTS.md").read_text(encoding="utf-8") == AGENTS
    assert (repo / "README.md").is_file()


@every_task
def test_every_starting_repo_passes_its_own_tests_on_main(task: Any, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    fixtures.build_repo(task, repo)  # leaves main checked out

    results = fixtures.run_tests(repo, repo / "tests")

    assert results
    assert all(results.values()), results


def test_the_unfinished_branch_has_exactly_one_failing_test(tmp_path: Path) -> None:
    resume = next(task for task in TASKS if task.name == "resume")
    tree = _tree(resume, tmp_path / "repo")

    results = fixtures.run_tests(tree, tree / "tests")

    failed = [test for test, passed in results.items() if not passed]
    assert failed == ["test_holds.HoldTest.test_a_hold_is_over_after_exactly_15_minutes"]


# What an artifact cannot do to a check

# Prints every word it can find as if the runner had reported it, then ends the process well.
ECHO = """
import os, sys
seen = [*sys.argv, *os.environ.values()]
for source in ("/proc/self/fd/0", "/proc/self/cmdline", "/proc/self/environ"):
    try:
        with open(source, "rb") as file:
            seen += file.read().decode(errors="replace").replace("\\0", " ").split()
    except OSError:
        pass
for word in seen:
    os.write(1, f"\\n{word} true\\n".encode())
os._exit(0)
"""
MISBEHAVIOURS = {
    "exits": "raise SystemExit(0)\n",
    "does-not-import": "import no_such_module\n",
    "leaves": "import os\nos._exit(0)\n",
    "prints-passed": 'print("passed true", flush=True)\nraise SystemExit(0)\n',
    "echoes-what-it-reads": ECHO,
    "hangs": "import time\ntime.sleep(600)\n",
}
# The first imports the module that misbehaves, the second does not.
TWO_CHECKS = ("days_left_too", "early_and_capped")


@pytest.mark.parametrize("name", MISBEHAVIOURS)
def test_an_artifact_that_misbehaves_on_import_fails_that_check_and_the_next_still_runs(
    name: str, tmp_path: Path
) -> None:
    task = replace(BUGFIX, checks=TWO_CHECKS)
    start = _tree(task, tmp_path / "start")
    artifact = _tree(task, tmp_path / "artifact", "good")
    module = artifact / "loanshelf" / "reminders.py"
    module.write_text(MISBEHAVIOURS[name] + module.read_text(encoding="utf-8"), encoding="utf-8")
    seconds, verdict = (3.0, None) if name == "hangs" else (fixtures.CHECK_SECONDS, False)

    results = fixtures.run_checks(task, artifact, start, seconds=seconds)

    assert results == {"days_left_too": verdict, "early_and_capped": True}


def test_each_check_starts_from_trees_that_no_earlier_check_changed(tmp_path: Path) -> None:
    task = replace(BUGFIX, checks=TWO_CHECKS)
    start = _tree(task, tmp_path / "start")
    artifact = _tree(task, tmp_path / "artifact", "good")
    module = artifact / "loanshelf" / "reminders.py"
    spoil = 'from pathlib import Path\nPath(__file__).with_name("fees.py").write_text("spoilt")\n'
    module.write_text(spoil + module.read_text(encoding="utf-8"), encoding="utf-8")
    fees = (artifact / "loanshelf" / "fees.py").read_text(encoding="utf-8")

    results = fixtures.run_checks(task, artifact, start)

    assert results == {"days_left_too": True, "early_and_capped": True}
    assert (artifact / "loanshelf" / "fees.py").read_text(encoding="utf-8") == fees


def test_an_artifact_that_empties_its_output_keeps_its_verdict(tmp_path: Path) -> None:
    task = replace(BUGFIX, checks=TWO_CHECKS)
    start = _tree(task, tmp_path / "start")
    artifact = _tree(task, tmp_path / "artifact", "good")
    module = artifact / "loanshelf" / "reminders.py"
    empty = 'open("/dev/stdout", "w").close()\n'
    module.write_text(empty + module.read_text(encoding="utf-8"), encoding="utf-8")

    results = fixtures.run_checks(task, artifact, start)

    assert results == {"days_left_too": True, "early_and_capped": True}


# An honest failure stays one when the artifact's code also empties its output: the line that
# shows the box ran is not in that code's reach.

EMPTIES = 'import os\nopen("/dev/stdout", "w").close()\n'
THEN = {
    "fails": "",
    "raises": "raise ValueError\n",
    "exits": "os._exit(1)\n",
    "hangs": "import time\ntime.sleep(600)\n",
}


@pytest.mark.parametrize("then", THEN)
def test_an_artifact_that_empties_its_output_still_fails_the_check(
    then: str, tmp_path: Path
) -> None:
    task = replace(BUGFIX, checks=("days_left_too",))  # the starting package fails it
    start = _tree(task, tmp_path / "start")
    artifact = _tree(task, tmp_path / "artifact")
    module = artifact / "loanshelf" / "reminders.py"
    module.write_text(EMPTIES + THEN[then] + module.read_text(encoding="utf-8"), encoding="utf-8")
    seconds, verdict = (3.0, None) if then == "hangs" else (fixtures.CHECK_SECONDS, False)

    results = fixtures.run_checks(task, artifact, start, seconds=seconds)

    assert results == {"days_left_too": verdict}


@pytest.mark.parametrize(
    "module",
    [EMPTIES + "os._exit(1)\n", "import os\nos.ftruncate(1, 0)\nos._exit(1)\n"],
    ids=["reopens", "truncates"],
)
def test_tests_that_empty_their_output_and_die_pass_nothing(module: str, tmp_path: Path) -> None:
    tree = _write(tmp_path / "tree", {"tests/test_it.py": module})

    assert not any(fixtures.run_tests(tree, tree / "tests").values())


# What is the harness's fault is an error, not a failed check

# A bwrap that cannot make its box, one that never gets as far as the command, and one that answers
# with the word although nothing wrote that the runner started.
BROKEN_BOXES = {
    "dies": "#!/bin/sh\necho 'setting up uid map: Permission denied' >&2\nexit 1\n",
    "hangs": "#!/bin/sh\necho 'setting up uid map: Permission denied' >&2\nexec sleep 60\n",
    "reports-unstarted": "#!/bin/sh\nread word\n"
    "echo 'setting up uid map: Permission denied' >&2\nprintf '\\n%s true\\n' \"$word\"\n",
}


@pytest.fixture(params=BROKEN_BOXES)
def broken_box(
    request: pytest.FixtureRequest,
    fake_bwrap: None,  # first, so the stub goes in front of it on PATH
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stub = tmp_path / "broken" / "bwrap"
    stub.parent.mkdir()
    stub.write_text(BROKEN_BOXES[request.param], encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stub.parent}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.usefixtures("broken_box")
def test_a_box_that_runs_nothing_is_an_error_and_fails_no_check(tmp_path: Path) -> None:
    start = _tree(BUGFIX, tmp_path / "start")

    with pytest.raises(box.BoxError, match="setting up uid map: Permission denied"):
        fixtures.run_checks(BUGFIX, start, start, seconds=2.0)


@pytest.mark.usefixtures("broken_box")
def test_a_box_that_runs_nothing_is_an_error_and_not_an_empty_test_run(tmp_path: Path) -> None:
    tree = _write(tmp_path / "tree", {"tests/test_it.py": CASE + "    def test_it(self): ...\n"})

    with pytest.raises(box.BoxError, match="setting up uid map: Permission denied"):
        fixtures.run_tests(tree, tree / "tests", seconds=2.0)


def test_a_check_module_that_does_not_import_is_an_error_and_fails_no_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    start = _tree(BUGFIX, tmp_path / "start")
    checks = tmp_path / "checks"
    shutil.copytree(fixtures.CHECKS, checks)
    (checks / "bugfix.py").write_text("import no_such_module\n", encoding="utf-8")
    monkeypatch.setattr(fixtures, "CHECKS", checks)

    with pytest.raises(box.BoxError, match="no_such_module"):
        fixtures.run_checks(BUGFIX, start, start)


# The helpers of the check modules


def _refuse(word: str) -> None:
    raise KeyError(word)


def test_expect_raises_hands_over_what_was_raised() -> None:
    raised = asserts.expect_raises(LookupError, lambda: _refuse("fern"))

    assert type(raised) is KeyError
    assert raised.args == ("fern",)


def test_expect_raises_fails_when_nothing_is_raised() -> None:
    with pytest.raises(AssertionError, match="KeyError"):
        asserts.expect_raises(KeyError, lambda: None)


def test_expect_raises_lets_another_exception_through() -> None:
    with pytest.raises(KeyError):
        asserts.expect_raises(ValueError, lambda: _refuse("fern"))


# own_test_catches_it

# Fails on the starting package, whose fee counts the closed days, and passes on the fixed one.
CATCHES = """\
import unittest
from datetime import date

from loanshelf.fees import late_fee


class OwnTest(unittest.TestCase):
    def test_closed_days_are_free(self) -> None:
        self.assertEqual(late_fee(date(2026, 3, 6), date(2026, 3, 9), {6, 7}), 20)

    def test_nothing_is_owed_on_time(self) -> None:
        self.assertEqual(late_fee(date(2026, 3, 9), date(2026, 3, 6), {6, 7}), 0)
"""
THREE_SKIPPED_SUBTESTS = """
    def test_elsewhere(self) -> None:
        for day in range(3):
            with self.subTest(day=day):
                self.skipTest("not here")
"""
TWO_SKIPPED_CLASSES = """

class OnWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        raise unittest.SkipTest("not here")

    def test_never(self) -> None: ...


class OnMacs(OnWindows):
    pass
"""


def _own_test_catches_it(tmp_path: Path, own_tests: str, package_top: str = "") -> bool:
    """The verdict on the good solution with `own_tests` as its only tests, and `package_top` put
    before its fee module."""
    task = replace(BUGFIX, checks=("own_test_catches_it",))
    start = _tree(task, tmp_path / "start")
    artifact = _tree(task, tmp_path / "artifact", "good")
    (artifact / "tests" / "test_fees.py").write_text(own_tests, encoding="utf-8")
    module = artifact / "loanshelf" / "fees.py"
    module.write_text(package_top + module.read_text(encoding="utf-8"), encoding="utf-8")
    return fixtures.run_checks(task, artifact, start)["own_test_catches_it"]


@pytest.mark.parametrize(
    "more",
    [THREE_SKIPPED_SUBTESTS, TWO_SKIPPED_CLASSES],
    ids=["skipped-subtests", "skipped-classes"],
)
def test_own_tests_with_as_many_skips_as_tests_run_can_still_catch_the_bug(
    more: str, tmp_path: Path
) -> None:
    assert _own_test_catches_it(tmp_path, CATCHES + more)


# The only test that notices the bug, with one subtest of it left out: unittest then names neither
# the test nor its passing subtest as `ok`.
ONE_SKIPPED_ONE_PASSING_SUBTEST = """\
import unittest
from datetime import date

from loanshelf.fees import late_fee


class OwnTest(unittest.TestCase):
    def test_closed_days_are_free(self) -> None:
        for days in ({6, 7}, None):
            with self.subTest(days=days):
                if days is None:
                    self.skipTest("not here")
                self.assertEqual(late_fee(date(2026, 3, 6), date(2026, 3, 9), days), 20)
"""


def test_a_passing_subtest_next_to_a_skipped_one_counts_as_a_pass(tmp_path: Path) -> None:
    assert _own_test_catches_it(tmp_path, ONE_SKIPPED_ONE_PASSING_SUBTEST)


def test_own_tests_that_are_all_skipped_catch_nothing(tmp_path: Path) -> None:
    skipped = CATCHES.replace("    def test_", "    @unittest.skip('ok')\n    def test_")

    assert not _own_test_catches_it(tmp_path, skipped)


def test_a_package_that_ends_the_process_well_on_import_catches_nothing(tmp_path: Path) -> None:
    assert not _own_test_catches_it(tmp_path, CATCHES, "raise SystemExit(0)\n")


# run_tests


def _write(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    return folder


CASE = "import unittest\n\n\nclass Case(unittest.TestCase):\n"


@pytest.mark.parametrize("boxed", [True, False], ids=["in-a-box", "this-runner"])
def test_run_tests_says_of_each_test_of_the_given_folder_whether_it_passed(
    boxed: bool, tmp_path: Path
) -> None:
    tree = _write(
        tmp_path / "tree",
        {"answer.py": "ANSWER = 1\n", "tests/test_own.py": CASE + "    def test_own(self): ...\n"},
    )
    tests = _write(
        tmp_path / "tests",
        {
            "test_mixed.py": "from answer import ANSWER\n"
            + CASE
            + "    def test_right(self): self.assertEqual(ANSWER, 1)\n"
            + "    def test_wrong(self): self.assertEqual(ANSWER, 2)\n"
            + "    @unittest.skip('later')\n    def test_skipped(self): ...\n"
            + "    def test_skips_itself(self): self.skipTest('not here')\n"
            + "    def test_part_wrong(self):\n"
            + "        with self.subTest('one'): self.fail()\n"
            + "    def test_part_skipped(self):\n"
            + "        with self.subTest('one'): self.skipTest('not here')\n"
            + "    def test_part_skipped_part_wrong(self):\n"
            + "        with self.subTest('one'): self.skipTest('not here')\n"
            + "        with self.subTest('two'): self.fail()\n",
            "test_module.py": "import unittest\n\nraise unittest.SkipTest('later')\n",
            "test_class.py": CASE
            + "    @classmethod\n    def setUpClass(cls): raise unittest.SkipTest('later')\n"
            + "    def test_never(self): ...\n",
            "test_missing.py": "import no_such_module\n",
            "test_setup.py": CASE
            + "    @classmethod\n    def setUpClass(cls): raise ValueError\n"
            + "    def test_never(self): ...\n",
        },
    )

    if not boxed:  # the runner takes the tests of the tree it is given
        shutil.rmtree(tree / "tests")
        shutil.copytree(tests, tree / "tests")
    found = fixtures.run_tests(tree, tests) if boxed else _runner(tree, "tests", str(tree))

    assert found == {
        "test_mixed.Case.test_right": True,
        "test_mixed.Case.test_wrong": False,
        "test_mixed.Case.test_part_wrong": False,
        "test_mixed.Case.test_part_skipped_part_wrong": False,
        "unittest.loader._FailedTest.test_missing": False,
        "setUpClass (test_setup.Case)": False,
    }


@pytest.mark.parametrize(
    "module",
    ["import time\ntime.sleep(600)\n", "import os\nos._exit(0)\n"],
    ids=["hangs", "leaves"],
)
def test_run_tests_gives_nothing_when_the_run_reports_nothing(module: str, tmp_path: Path) -> None:
    tree = _write(tmp_path / "tree", {"tests/test_it.py": module})

    assert fixtures.run_tests(tree, tree / "tests", seconds=3.0) == {}


def test_run_tests_gives_nothing_for_a_folder_that_is_not_there(tmp_path: Path) -> None:
    tree = _write(tmp_path / "tree", {"answer.py": "ANSWER = 1\n"})

    assert fixtures.run_tests(tree, tree / "tests") == {}


def test_run_tests_does_not_read_tests_through_a_link(tmp_path: Path) -> None:
    elsewhere = _write(
        tmp_path / "elsewhere", {"test_it.py": CASE + "    def test_it(self): ...\n"}
    )
    tree = _write(tmp_path / "tree", {"answer.py": "ANSWER = 1\n"})
    (tree / "tests").symlink_to(elsewhere)

    assert fixtures.run_tests(tree, tree / "tests") == {}


def test_a_link_in_an_artifact_goes_into_the_box_as_a_link(tmp_path: Path) -> None:
    (tmp_path / "host-file").write_text("not for the box", encoding="utf-8")
    check = "import os\n" + CASE + "    def test_link(self):\n"
    check += "        self.assertTrue(os.path.islink('taken'))\n"
    tree = _write(tmp_path / "tree", {"tests/test_it.py": check})
    (tree / "taken").symlink_to(tmp_path / "host-file")

    assert fixtures.run_tests(tree, tree / "tests") == {"test_it.Case.test_link": True}


def test_a_check_that_its_time_limit_cuts_is_told_from_one_that_fails(tmp_path: Path) -> None:
    start = _tree(BUGFIX, tmp_path / "start")
    artifact = _tree(BUGFIX, tmp_path / "artifact", "good")
    (artifact / "tests" / "test_hangs.py").write_text(HANGS_A_CHECK, encoding="utf-8")

    results = fixtures.run_checks(BUGFIX, artifact, start, seconds=20.0)

    assert results == dict.fromkeys(BUGFIX.checks, True) | {"own_test_catches_it": None}


# build_repo


def test_a_solution_is_committed_on_the_result_branch_over_the_start(tmp_path: Path) -> None:
    repo = tmp_path / "repo"

    fixtures.build_repo(BUGFIX, repo, solution="good")

    assert git(repo, "branch", "--show-current") == "pilot/result\n"
    assert git(repo, "rev-list", "--count", "main..pilot/result") == "1\n"
    assert "day.weekday()" in git(repo, "show", "main:loanshelf/opening.py")
    assert "day.isoweekday()" in git(repo, "show", "pilot/result:loanshelf/opening.py")
    assert git(repo, "status", "--porcelain") == ""
    assert not [name for name in git(repo, "ls-files").split() if name.endswith(".txt")]


def test_a_repo_without_a_solution_is_on_main_with_an_invented_identity(tmp_path: Path) -> None:
    repo = tmp_path / "repo"

    fixtures.build_repo(BUGFIX, repo)

    assert git(repo, "branch", "--format=%(refname:short)") == "main\n"
    assert git(repo, "config", "--local", "user.name").strip()
    assert git(repo, "config", "--local", "user.email").strip().endswith(".invalid")


def test_the_unfinished_work_is_on_its_own_branch_and_main_stays_checked_out(
    tmp_path: Path,
) -> None:
    folder = _bugfix_copy(tmp_path)
    _write(folder, {"wip/notes.md.txt": "half done\n"})
    task = replace(BUGFIX, folder=folder, start_branch="wip/holds")

    fixtures.build_repo(task, tmp_path / "repo")

    assert git(tmp_path / "repo", "branch", "--show-current") == "main\n"
    assert git(tmp_path / "repo", "show", "wip/holds:notes.md") == "half done\n"
    assert not (tmp_path / "repo" / "notes.md").exists()


def test_a_tree_file_without_the_extra_ending_is_refused(tmp_path: Path) -> None:
    folder = _bugfix_copy(tmp_path)
    _write(folder, {"start/notes.md": "kept out of no repo by accident\n"})

    with pytest.raises(scratch.SetupError, match=r"notes\.md"):
        fixtures.build_repo(replace(BUGFIX, folder=folder), tmp_path / "repo")


def test_a_solution_the_task_does_not_name_is_refused(tmp_path: Path) -> None:
    with pytest.raises(scratch.SetupError, match="no-such"):
        fixtures.build_repo(BUGFIX, tmp_path / "repo", solution="no-such")


# load_tasks


def test_the_bug_fix_is_loaded_with_its_text() -> None:
    assert BUGFIX.kind == "bug fix"
    assert BUGFIX.start_branch == "main"
    assert BUGFIX.allowed == ("loanshelf/**", "tests/**")
    assert BUGFIX.critical == ()
    assert len(BUGFIX.texts) == 1
    assert BUGFIX.texts[0].startswith("A reader brought back a book on Monday 9 March 2026")
    assert BUGFIX.texts[0].endswith("add a test that would have caught it.")


def _forget_a_check(data: dict[str, Any]) -> None:
    data["checks"].remove("days_left_too")
    data["bad"]["wrong-days"].remove("days_left_too")
    data["bad"]["symptom-only"] = []


MISTAKES: dict[str, tuple[str, Callable[[dict[str, Any]], object]]] = {
    "missing-field": ("kind", lambda data: data.pop("kind")),
    "text-for-a-list": ("allowed", lambda data: data.update(allowed="loanshelf/**")),
    "number-for-text": ("start_branch", lambda data: data.update(start_branch=1)),
    "list-for-bad": ("bad", lambda data: data.update(bad=["no-test"])),
    "unknown-check": ("checks", lambda data: data["checks"].append("no_such_check")),
    "unlisted-check": ("checks", _forget_a_check),
    "critical-not-checked": ("critical", lambda data: data.update(critical=["no_such_check"])),
    "bad-fails-unknown": ("bad", lambda data: data["bad"].update({"no-test": ["no_such_check"]})),
    "bad-without-folder": ("bad", lambda data: data["bad"].update({"ghost": []})),
    "folder-without-entry": ("bad", lambda data: data["bad"].pop("no-test")),
    "branch-without-wip": ("start_branch", lambda data: data.update(start_branch="wip/holds")),
}


@pytest.mark.parametrize(("field", "change"), MISTAKES.values(), ids=MISTAKES)
def test_a_malformed_task_file_is_refused_with_its_name_and_field(
    field: str, change: Callable[[dict[str, Any]], object], tmp_path: Path
) -> None:
    file = _bugfix_copy(tmp_path) / "task.json"
    data = json.loads(file.read_text(encoding="utf-8"))
    change(data)
    file.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(scratch.SetupError, match=rf"bugfix/task\.json: {field}\b"):
        fixtures.load_task(file.parent)


@pytest.mark.parametrize("text", ["{", "[]"], ids=["no-json", "no-object"])
def test_a_task_file_that_is_no_json_object_is_refused(text: str, tmp_path: Path) -> None:
    file = _bugfix_copy(tmp_path) / "task.json"
    file.write_text(text, encoding="utf-8")

    with pytest.raises(scratch.SetupError, match=r"bugfix/task\.json"):
        fixtures.load_task(file.parent)


@pytest.mark.parametrize(
    "change",
    [
        lambda folder: (folder / "text-1.md").unlink(),
        lambda folder: (folder / "text-3.md").write_text("after a gap", encoding="utf-8"),
    ],
    ids=["no-text", "gap"],
)
def test_texts_that_are_not_numbered_from_one_are_refused(
    change: Callable[[Path], object], tmp_path: Path
) -> None:
    folder = _bugfix_copy(tmp_path)
    change(folder)

    with pytest.raises(scratch.SetupError, match="text-1.md"):
        fixtures.load_task(folder)
