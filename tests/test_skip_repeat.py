"""The CI workflow's step that skips a push to main whose files a pull request already tested.

The step's script comes out of the YAML and runs with bash in a made-up repo. A fake `gh`, first in
PATH, answers from files: no test reaches GitHub.
"""

import json
import os
import re
import subprocess
import textwrap
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest
import reaping
from support import commit_all, git
from test_dogfood import STANDARD, step_named, workflow_steps

STEP = "Look for a pull request run that tested these files"
NOT_TESTED = "steps.tested.outputs.run == ''"
WORKFLOW = ".github/workflows/coven-check.yml"
RUN_URL = "https://github.com/octo/demo/actions/runs/7"
# Answers only the two calls the step makes, from files next to it; anything else fails.
FAKE_GH = """#!/usr/bin/env bash
here=$(dirname "$0")
printf '%s\\n' "$*" >> "$here/calls"
case "$*" in
  "api repos/octo/demo/actions/workflows/coven-check.yml/runs?event=pull_request&head_sha="*) name=runs ;;
  "api repos/octo/demo/commits/"*"/pulls?per_page=100") name=pulls ;;
  *) exit 64 ;;
esac
cat "$here/$name"
[ ! -e "$here/$name.fails" ]
"""


def script() -> str:
    """The step's bash script, as the runner gets it."""
    return textwrap.dedent(step_named(STEP).split("        run: |\n", 1)[1])


@dataclass
class Push:
    """A push to main of the merge of `head` on top of `before`, and what GitHub knows about it."""

    repo: Path
    fake: Path
    before: str
    head: str
    runs: dict = field(default_factory=dict)
    pulls: list = field(default_factory=list)

    def merge(self, *parents: str, tree: str | None = None) -> None:
        """Put main on a commit with these parents and the files of `tree` (default: `head`)."""
        flags = [flag for parent in parents for flag in ("-p", parent)]
        commit = git(
            self.repo, "commit-tree", f"{tree or self.head}^{{tree}}", *flags, "-m", "merge"
        )
        git(self.repo, "reset", "-q", "--hard", commit.strip())

    def answer(self, name: str, text: str) -> None:
        (self.fake / name).write_text(text)

    def decide(self) -> subprocess.CompletedProcess[str]:
        """Run the step the way the runner does, with an empty output and summary file."""
        for name, known in (("runs", self.runs), ("pulls", self.pulls)):
            if not (self.fake / name).exists():
                self.answer(name, json.dumps(known))
        for name in ("output", "summary"):
            (self.fake / name).write_text("")
        env = {
            **os.environ,
            "PATH": f"{self.fake}{os.pathsep}{os.environ['PATH']}",
            "BEFORE": self.before,
            "GH_TOKEN": "fake",
            "GITHUB_OUTPUT": str(self.fake / "output"),
            "GITHUB_STEP_SUMMARY": str(self.fake / "summary"),
            "GITHUB_REF_NAME": "main",
            "GITHUB_REPOSITORY": "octo/demo",
            "GITHUB_WORKFLOW_REF": f"octo/demo/{WORKFLOW}@refs/heads/main",
        }
        return reaping.run_reaped(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script()],
            timeout=60,
            cwd=self.repo,
            env=env,
        )

    def output(self) -> str:
        return (self.fake / "output").read_text()


def run_entry(push: Push, **changed: object) -> dict:
    """A pull request run on `head` that passed, in the fields of GitHub's API."""
    return {
        "path": WORKFLOW,
        "event": "pull_request",
        "head_sha": push.head,
        "status": "completed",
        "conclusion": "success",
        "run_number": 7,
        "run_started_at": "2027-01-01T07:00:00Z",
        "html_url": RUN_URL,
        "pull_requests": [],
        **changed,
    }


def pull_entry(push: Push, **changed: object) -> dict:
    return {
        "merged_at": "2027-01-01T08:00:00Z",
        "base": {"ref": "main"},
        "head": {"sha": push.head},
        **changed,
    }


def set_runs(push: Push, *entries: dict) -> None:
    push.runs = {"total_count": len(entries), "workflow_runs": list(entries)}


@pytest.fixture
def push(git_repo: Path, tmp_path: Path) -> Push:
    """A merge that was tested as a pull request: every condition for the skip holds."""
    fake = tmp_path / "fake"
    fake.mkdir()
    (fake / "gh").write_text(FAKE_GH)
    (fake / "gh").chmod(0o755)
    before = git(git_repo, "rev-parse", "HEAD").strip()
    (git_repo / "feature").write_text("new\n")
    commit_all(git_repo)
    push = Push(git_repo, fake, before, git(git_repo, "rev-parse", "HEAD").strip())
    push.merge(before, push.head)
    set_runs(push, run_entry(push))
    push.pulls = [pull_entry(push)]
    return push


def assert_check_runs(push: Push) -> None:
    done = push.decide()
    assert done.returncode == 0, done.stderr
    assert push.output() == ""
    assert "Running the full check" in done.stdout
    assert (push.fake / "summary").read_text() == ""


def test_a_merge_its_pull_request_tested_is_skipped_and_names_the_run(push: Push):
    done = push.decide()
    assert done.returncode == 0, done.stderr
    assert push.output() == f"run={RUN_URL}\n"
    assert RUN_URL in done.stdout
    assert RUN_URL in (push.fake / "summary").read_text()
    assert (push.fake / "calls").read_text().count(push.head) == 2


def other_commit(push: Push) -> str:
    """A commit on top of `before` that is not in the pull request."""
    tree = f"{push.before}^{{tree}}"
    return git(push.repo, "commit-tree", tree, "-p", push.before, "-m", "other").strip()


def squash(push: Push) -> None:
    push.merge(push.before)


def octopus(push: Push) -> None:
    push.merge(push.before, push.head, other_commit(push))


def first_push(push: Push) -> None:
    push.before = "0" * 40


def no_before(push: Push) -> None:
    push.before = ""


def force_push(push: Push) -> None:
    push.before = other_commit(push)


def direct_push(push: Push) -> None:
    (push.repo / "direct").write_text("x\n")
    commit_all(push.repo)


def main_moved(push: Push) -> None:
    """The merge keeps the pull request's files, but main had a commit it did not have."""
    push.before = other_commit(push)
    push.merge(push.before, push.head)


def files_differ(push: Push) -> None:
    push.merge(push.before, push.head, tree=push.before)


@pytest.mark.parametrize(
    "change",
    [
        squash,
        octopus,
        first_push,
        no_before,
        force_push,
        direct_push,
        main_moved,
        files_differ,
    ],
)
def test_a_push_that_is_not_the_tested_merge_runs_the_check(
    push: Push, change: Callable[[Push], None]
):
    change(push)
    assert_check_runs(push)
    assert not (push.fake / "calls").exists()  # git alone settles it


@pytest.mark.parametrize(
    "changed",
    [
        {"conclusion": "failure"},
        {"conclusion": "cancelled"},
        {"conclusion": "skipped"},
        {"conclusion": None, "status": "in_progress"},
        {"path": ".github/workflows/other.yml"},
        {"event": "push"},
        {"head_sha": "1" * 40},
        {"pull_requests": [{"base": {"ref": "release"}}]},
        {"run_number": None},
        {"run_started_at": None},
        {"html_url": None},
        {"html_url": f"{RUN_URL}\nrun=x"},
    ],
    ids=str,
)
def test_a_run_that_does_not_prove_the_files_runs_the_check(push: Push, changed: dict):
    set_runs(push, run_entry(push, **changed))
    assert_check_runs(push)


def test_no_run_at_all_runs_the_check(push: Push):
    set_runs(push)
    assert_check_runs(push)


@pytest.mark.parametrize("newest_first", [True, False])
def test_the_newest_run_decides_over_an_older_one_that_passed(push: Push, newest_first: bool):
    older = run_entry(push)
    newest = run_entry(
        push, run_number=8, run_started_at="2027-01-01T07:30:00Z", conclusion="failure"
    )
    set_runs(push, *([newest, older] if newest_first else [older, newest]))
    assert_check_runs(push)


def test_an_older_run_that_failed_does_not_undo_the_newest(push: Push):
    older = run_entry(
        push, run_number=6, run_started_at="2027-01-01T06:00:00Z", conclusion="failure"
    )
    set_runs(push, older, run_entry(push))
    push.decide()
    assert push.output() == f"run={RUN_URL}\n"


def test_an_older_run_that_was_started_again_and_failed_runs_the_check(push: Push):
    again = run_entry(
        push, run_number=6, run_started_at="2027-01-01T07:30:00Z", conclusion="failure"
    )
    set_runs(push, run_entry(push), again)
    assert_check_runs(push)


def test_an_older_run_that_was_started_again_and_passed_does_not_hide_a_newer_failure(push: Push):
    newer = run_entry(push, run_number=8, conclusion="failure")
    set_runs(push, run_entry(push, run_started_at="2027-01-01T07:30:00Z"), newer)
    assert_check_runs(push)


def test_runs_beyond_the_first_page_run_the_check(push: Push):
    push.runs["total_count"] = 101
    assert_check_runs(push)


@pytest.mark.parametrize(
    "changed",
    [{"merged_at": None}, {"base": {"ref": "release"}}, {"head": {"sha": "1" * 40}}],
    ids=str,
)
def test_a_commit_without_a_pull_request_merged_here_runs_the_check(push: Push, changed: dict):
    push.pulls = [pull_entry(push, **changed)]
    assert_check_runs(push)


def test_a_commit_of_no_pull_request_runs_the_check(push: Push):
    push.pulls = []
    assert_check_runs(push)


@pytest.mark.parametrize("name", ["runs", "pulls"])
@pytest.mark.parametrize(
    "text", ["", "null", "{", "[]", "{}", '"text"', '{"message": "Not Found"}', "<html>"]
)
def test_an_unexpected_answer_runs_the_check(push: Push, name: str, text: str):
    push.answer(name, text)
    assert_check_runs(push)


@pytest.mark.parametrize("name", ["runs", "pulls"])
def test_a_gh_that_fails_runs_the_check_whatever_it_printed(push: Push, name: str):
    push.answer(f"{name}.fails", "")
    assert_check_runs(push)


def test_the_step_comes_right_after_the_checkout_and_only_on_a_push():
    steps = workflow_steps()
    assert "actions/checkout@" in steps[0]
    assert f"name: {STEP}\n" in steps[1]
    assert "        id: tested\n" in steps[1]
    assert "        if: github.event_name == 'push'\n" in steps[1]


def test_a_step_that_breaks_does_not_fail_the_job():
    assert "        continue-on-error: true\n" in step_named(STEP)


def test_the_script_takes_no_workflow_expression():
    assert "${{" not in script()


def test_every_later_step_runs_only_when_nothing_tested_the_files():
    later = workflow_steps()[2:]
    assert later
    for step in later:
        conditions = re.findall(r"^        if: (.*)$", step, re.MULTILINE)
        assert len(conditions) == 1, step
        *own, last = conditions[0].split(" && ")
        assert last == NOT_TESTED, step
        # `&&` binds before `||`: an alternative needs its brackets.
        assert all("||" not in part or re.fullmatch(r"\(.*\)", part) for part in own), step


def test_the_workflow_may_only_read():
    text = (STANDARD / "workflows/coven-check.yml").read_text()
    permissions = re.findall(r"^permissions:\n((?:  .*\n)+)", text, re.MULTILINE)
    assert permissions == ["  actions: read\n  contents: read\n  pull-requests: read\n"]
    assert text.count("permissions:") == 1
