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
from test_dogfood import (
    IN_PARTS,
    ONE_JOB,
    TEMPLATES,
    setup_steps,
    step_with,
    template,
    workflow_jobs,
    workflow_steps,
)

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


def script(name: str = ONE_JOB, job: str = "check", step: str = STEP) -> str:
    """A step's bash script, as the runner gets it. Both templates hold the same look-up step."""
    found = step_with(name, job, f"name: {step}\n")
    return textwrap.dedent(found.split("        run: |\n", 1)[1])


def run_script(
    text: str, fake: Path, cwd: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run a step's script the way the runner does, with an empty output and summary file."""
    for name in ("output", "summary"):
        (fake / name).write_text("")
    files = {
        "GITHUB_OUTPUT": str(fake / "output"),
        "GITHUB_STEP_SUMMARY": str(fake / "summary"),
    }
    return reaping.run_reaped(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", text],
        timeout=60,
        cwd=cwd,
        env={**os.environ, **files, **env},
    )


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
        for name, known in (("runs", self.runs), ("pulls", self.pulls)):
            if not (self.fake / name).exists():
                self.answer(name, json.dumps(known))
        env = {
            "PATH": f"{self.fake}{os.pathsep}{os.environ['PATH']}",
            "BEFORE": self.before,
            "GH_TOKEN": "fake",
            "GITHUB_REF_NAME": "main",
            "GITHUB_REPOSITORY": "octo/demo",
            "GITHUB_WORKFLOW_REF": f"octo/demo/{WORKFLOW}@refs/heads/main",
        }
        return run_script(script(), self.fake, self.repo, env)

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
@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ({"conclusion": "failure"}, {}),
        ({"conclusion": None, "status": "in_progress"}, {}),
        ({}, {"conclusion": "failure"}),
    ],
    ids=["older failed", "older still runs", "newer failed"],
)
def test_one_run_that_did_not_pass_runs_the_check(
    push: Push, older: dict, newer: dict, newest_first: bool
):
    # Two pull requests can share a head commit and have different bases. GitHub may not say which
    # one a run belongs to, so the run that passed may not be the merged one's.
    later = {"run_number": 8, "run_started_at": "2027-01-01T07:30:00Z"}
    runs = [run_entry(push, **older), run_entry(push, **newer, **later)]
    set_runs(push, *(reversed(runs) if newest_first else runs))
    assert_check_runs(push)


def test_two_runs_that_both_passed_skip_the_check(push: Push):
    other = run_entry(push, run_number=6, html_url=RUN_URL.replace("/7", "/6"))
    set_runs(push, run_entry(push), other)
    done = push.decide()
    assert done.returncode == 0, done.stderr
    assert push.output() == f"run={RUN_URL}\n"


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


def test_both_templates_look_a_tested_run_up_with_the_same_step():
    one, parts = (step_with(ONE_JOB, "check", STEP), step_with(IN_PARTS, "tested", STEP))
    assert parts.rstrip("\n") == one.rstrip("\n")


@pytest.mark.parametrize(("name", "job"), [(ONE_JOB, "check"), (IN_PARTS, "tested")])
def test_the_step_comes_right_after_the_checkout_and_only_on_a_push(name: str, job: str):
    steps = workflow_steps(name, job)
    assert "actions/checkout@" in steps[0]
    assert f"name: {STEP}\n" in steps[1]
    assert "        id: tested\n" in steps[1]
    assert "        if: github.event_name == 'push'\n" in steps[1]


def test_a_step_that_breaks_does_not_fail_the_job():
    assert "        continue-on-error: true\n" in step_with(ONE_JOB, "check", STEP)


@pytest.mark.parametrize(("name", "deciding"), [(ONE_JOB, 2), (IN_PARTS, 1)])
def test_every_later_step_runs_only_when_nothing_tested_the_files(name: str, deciding: int):
    later = workflow_steps(name, "check")[deciding:]
    assert later
    for step in later:
        conditions = re.findall(r"^        if: (.*)$", step, re.MULTILINE)
        assert len(conditions) == 1, step
        *own, last = conditions[0].split(" && ")
        assert last == NOT_TESTED, step
        # `&&` binds before `||`: an alternative needs its brackets.
        assert all("||" not in part or re.fullmatch(r"\(.*\)", part) for part in own), step


@pytest.mark.parametrize("name", TEMPLATES)
def test_the_workflow_may_only_read(name: str):
    text = template(name)
    permissions = re.findall(r"^permissions:\n((?:  .*\n)+)", text, re.MULTILINE)
    assert permissions == ["  actions: read\n  contents: read\n  pull-requests: read\n"]
    assert text.count("permissions:") == 1


# --- the jobs of the check in parts --------------------------------------------------


def without_the_skip(step: str) -> str:
    """The step as a job has it that runs only when nothing tested the files."""
    step = step.replace(f"        if: {NOT_TESTED}\n", "")
    step = re.sub(rf"if: \((.*)\) && {re.escape(NOT_TESTED)}\n", r"if: \1\n", step)
    return step.replace(f" && {NOT_TESTED}\n", "\n")


def test_both_templates_set_a_job_up_with_the_same_steps():
    one = setup_steps(ONE_JOB, "check")
    assert setup_steps(IN_PARTS, "check") == one
    assert setup_steps(IN_PARTS, "part") == [without_the_skip(step) for step in one]


def test_the_parts_run_when_the_look_up_named_no_run():
    jobs = workflow_jobs(IN_PARTS)
    assert list(jobs) == ["tested", "part", "check"]
    assert "    outputs:\n      run: ${{ steps.tested.outputs.run }}\n" in jobs["tested"]
    assert "    needs: tested\n    if: needs.tested.outputs.run == ''\n" in jobs["part"]


def test_one_failing_part_does_not_stop_the_others():
    strategy = "    strategy:\n      fail-fast: false\n      matrix:\n        part: [@PART_LIST@]\n"
    assert strategy in workflow_jobs(IN_PARTS)["part"]


@pytest.mark.parametrize("job", ["part", "check"])
def test_no_failure_is_passed_over_in_a_job_that_checks(job: str):
    assert "continue-on-error" not in workflow_jobs(IN_PARTS)[job]


def test_the_required_job_always_runs_after_both_others():
    # GitHub counts a skipped required check as passed.
    assert workflow_jobs(IN_PARTS)["check"].startswith(
        "    needs: [tested, part]\n    if: always()\n"
    )


JUDGE = "Judge the other two jobs"
RESULTS = ("success", "failure", "cancelled", "skipped")


def test_the_required_job_judges_the_others_before_anything_else():
    first = workflow_steps(IN_PARTS, "check")[0]
    assert f"name: {JUDGE}\n        id: tested\n" in first
    assert "        if:" not in first
    assert "continue-on-error" not in first
    assert "          TESTED: ${{ needs.tested.result }}\n" in first
    assert "          PART: ${{ needs.part.result }}\n" in first
    assert "          RUN: ${{ needs.tested.outputs.run }}\n" in first


@pytest.mark.parametrize("run", [RUN_URL, ""], ids=["named", "no run"])
@pytest.mark.parametrize("part", RESULTS)
@pytest.mark.parametrize("tested", RESULTS)
def test_what_the_required_job_makes_of_the_others(
    tmp_path: Path, tested: str, part: str, run: str
):
    env = {"TESTED": tested, "PART": part, "RUN": run}
    done = run_script(script(IN_PARTS, "check", JUDGE), tmp_path, tmp_path, env)
    output, summary = ((tmp_path / name).read_text() for name in ("output", "summary"))
    if (tested, part, run) == ("success", "skipped", RUN_URL):
        assert (done.returncode, output) == (0, f"run={RUN_URL}\n")
        assert RUN_URL in summary
        return
    joins = (tested, part, run) == ("success", "success", "")
    assert done.returncode == (0 if joins else 1)
    assert (output, summary) == ("", "")
    assert ("::error::" in done.stdout) == (not joins)
