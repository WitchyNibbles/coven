"""What a kept run is worth: the hidden checks, the regressions and the drift of what it left, the
mark of a run off its route, and the diffs that a person reads blind.

The bundle is the agent's, so git reads it only in a box, against the start as the harness builds
it. On the host what it holds is plain files.
"""

from __future__ import annotations

import contextlib
import json
import re
import shlex
import shutil
import string
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Final

from scratch import git

from pilot.box import BoxError
from pilot.evidence import ERRORS, in_box
from pilot.fixtures import RESULT_BRANCH, Task, build_repo, load_tasks, run_checks, run_tests
from pilot.ledger import ROUTES, Cell, Refused, by_digest
from pilot.play import ADAPTIVE, Outcome

ADAPTIVE_SKILL: Final = "coven:adaptive-development"
SDD_SKILL: Final = "coven:subagent-driven-development"
# What the routes themselves ask for: counted, never drift, and not part of the change.
PROCESS_FOLDERS: Final = ("docs/plans/", "docs/specs/", "docs/superpowers/", ".superpowers/")
IGNORE_FILE: Final = ".gitignore"
QUESTIONS: Final = (  # fixed before the first run
    "Does each rule live in one place?",
    "Is no logic repeated?",
    "Do names and layout follow the repo?",
    "Do the tests check behaviour?",
    "Is nothing there that the task did not need?",
)
NOTHING: Final = "nothing to read\n"
UNREAD: Final = "this run could not be read, so its diff is not here\n"

# Run in a box whose root holds `result.bundle` and the harness's `start/`. It prints nothing
# without a result branch, and else, NUL after each word: the tree of the start, then the status
# and the path of each file that differs on the result branch, whose files it puts in `tree/`.
# The repo's own attributes outrank the agent's, which could hide or rewrite what a file holds.
OPEN: Final = f"""
set -e
git clone -q --mirror result.bundle repo
git -C repo rev-parse -q --verify refs/heads/{RESULT_BRANCH} >/dev/null || exit 0
mkdir -p repo/info tree
echo '* !diff !text !eol !ident !filter !working-tree-encoding' >repo/info/attributes
export GIT_INDEX_FILE="$PWD/index"
git -C repo --work-tree=../start add -A -f
start=$(git -C repo write-tree)
rm index
git -C repo --work-tree=../tree read-tree -u --reset refs/heads/{RESULT_BRANCH}
printf '%s\\0' "$start"
git -C repo diff-tree -r -z --no-renames --name-status "$start" refs/heads/{RESULT_BRANCH}
"""


@dataclass(frozen=True)
class Score:
    checks: Mapping[str, bool]
    critical_failed: tuple[str, ...]
    regressions: tuple[str, ...]
    own_tests_pass: bool
    drift: tuple[str, ...]
    process_files: int
    changed_tests: tuple[str, ...]
    route_note: str  # "", "off route" or "without SDD"
    solved: bool  # every hidden check passes and no regression
    starting_tests_unreported: bool = False  # on the result; its regressions say nothing then
    checks_cut: tuple[str, ...] = ()  # hidden checks that the time limit cut; they count as failed
    own_tests_unreported: bool = False  # it has a tests folder; own_tests_pass says nothing then


@dataclass(frozen=True)
class _Change:
    """What the result branch makes of the start, in a box root that lasts as long as this."""

    root: Path
    start: Path  # the files of the start branch, as the harness builds them
    tree: Path  # the files of the result branch
    start_tree: str  # git's name, in `root/repo`, for the files of `start`
    files: tuple[tuple[str, str], ...]  # (status, path) of each file that differs


@contextlib.contextmanager
def _opened(task: Task, bundle: Path | None) -> Iterator[_Change | None]:
    """The change that `bundle` holds; None without a bundle or without a result branch."""
    if bundle is None:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="coven-pilot-score-") as folder:
        root = Path(folder).resolve()
        start = root / "start"
        build_repo(task, start)
        git(start, "checkout", "-q", task.start_branch)
        shutil.rmtree(start / ".git")
        shutil.copyfile(bundle, root / "result.bundle")
        words = in_box(root, root, OPEN).decode(errors="replace").split("\0")[:-1]
        if not words:
            yield None
            return
        files = tuple(zip(words[1::2], words[2::2], strict=True))
        yield _Change(root, start, root / "tree", words[0], files)


def _lines(file: Path) -> Counter[bytes]:
    """The lines of a file an agent may have written; none for what is no plain file."""
    if file.is_symlink() or not file.is_file():
        return Counter()
    return Counter(file.read_bytes().splitlines())


def _adds_only_worktree_lines(old: Path, new: Path) -> bool:
    before, after = _lines(old), _lines(new)
    added = [line.strip() for line in after - before]
    patterns = [line for line in added if line and not line.startswith(b"#")]
    return not before - after and bool(patterns) and all(b"worktree" in line for line in patterns)


def _is_process(change: _Change, status: str, path: str) -> bool:
    if path.startswith(PROCESS_FOLDERS):
        return True
    if PurePosixPath(path).name != IGNORE_FILE or status == "D":
        return False
    return _adds_only_worktree_lines(change.start / path, change.tree / path)


def _route_note(route: str, outcome: Outcome) -> str:
    adaptive = ADAPTIVE_SKILL in outcome.skills
    if route == ADAPTIVE:
        dones = (text for kind, text in outcome.messages if kind == "DONE")
        named = all(re.search(r"\bstrategy\b", text, re.IGNORECASE) for text in dones)
        return "" if adaptive and named else "off route"
    if adaptive:
        return "off route"
    return "" if SDD_SKILL in outcome.skills else "without SDD"


def _nothing_passed(task: Task, route_note: str) -> Score:
    return Score(
        checks=dict.fromkeys(task.checks, False),
        critical_failed=task.critical,
        regressions=(),
        own_tests_pass=False,
        drift=(),
        process_files=0,
        changed_tests=(),
        route_note=route_note,
        solved=False,
    )


def _measured(task: Task, change: _Change, route_note: str) -> Score:
    start_tests = change.start / "tests"
    before = run_tests(change.start, start_tests)
    if not before:  # these are the harness's own: without them a broken test would not show
        raise BoxError(f"{task.name}: the starting tests gave no result on the start")
    results = run_checks(task, change.tree, change.start)
    checks = {check: passed is True for check, passed in results.items()}
    now = run_tests(change.tree, start_tests)
    regressions = tuple(test for test, passed in before.items() if passed and not now.get(test))
    own_tests = change.tree / "tests"
    own = run_tests(change.tree, own_tests)
    process = [path for status, path in change.files if _is_process(change, status, path)]
    drift = tuple(
        path
        for _, path in change.files
        if path not in process and not any(fnmatchcase(path, glob) for glob in task.allowed)
    )
    return Score(
        checks=checks,
        critical_failed=tuple(check for check in task.critical if not checks[check]),
        regressions=regressions,
        own_tests_pass=bool(own) and all(own.values()),
        drift=drift,
        process_files=len(process),
        changed_tests=tuple(
            path for status, path in change.files if status != "A" and path.startswith("tests/")
        ),
        route_note=route_note,
        solved=all(checks.values()) and not regressions,
        # a box that was cut at its time limit, or code that ends the process of its tests
        starting_tests_unreported=not now,
        checks_cut=tuple(check for check, passed in results.items() if passed is None),
        # no folder of its own, or a link, is a run without tests and not a doubt
        own_tests_unreported=not own and own_tests.is_dir() and not own_tests.is_symlink(),
    )


def score(task: Task, route: str, bundle: Path | None, outcome: Outcome) -> Score:
    """The score of one run. A box that cannot be made raises: it says nothing about the run."""
    route_note = _route_note(route, outcome)
    with _opened(task, bundle) as change:
        if change is None:
            return _nothing_passed(task, route_note)
        return _measured(task, change, route_note)


# The blind diffs


def why_unread(error: BaseException) -> str:
    """What a person reads of one of `ERRORS`; a box past its time says no command line."""
    if isinstance(error, subprocess.TimeoutExpired):
        return f"a box ran past {error.timeout:g} s"
    return str(error)


def _diff(change: _Change) -> str:
    """The change without its process files."""
    ignored = [
        path
        for status, path in change.files
        if PurePosixPath(path).name == IGNORE_FILE and _is_process(change, status, path)
    ]
    excluded = [f":(exclude,literal){path}" for path in (*PROCESS_FOLDERS, *ignored)]
    words = [
        *("git", "-C", "repo", "diff", "--no-renames", "--no-ext-diff", "--no-textconv"),
        *(change.start_tree, f"refs/heads/{RESULT_BRANCH}", "--", ".", *excluded),
    ]
    return in_box(change.root, change.root, shlex.join(words)).decode(errors="replace")


def _readable_diff(task: Task, bundle: Path | None) -> str:
    """The diff to read of a run that kept `bundle`; "" when there is none."""
    with _opened(task, bundle) as change:
        return "" if change is None else _diff(change)


def _page(label: str, task: Task, diff: str | None) -> str:
    """What the person reads under `label`: what was asked, the same for both routes of a task, and
    what came of it; `diff` is None when the run could not be read."""
    asked = "\n\n".join(task.texts)
    head = f"Diff {label}\n\nWhat was asked:\n\n{asked}\n\n"
    if diff is None:
        return head + UNREAD
    if not diff:
        return head + NOTHING
    questions = "".join(f"- {question}\n" for question in QUESTIONS)
    return f"{head}{questions}\n{diff}"


def _section(diff: str | None) -> str:
    if diff is None:
        return UNREAD
    if not diff:
        return NOTHING
    return "".join(f"- {question} yes / no: ___\n" for question in QUESTIONS)


def _sheet(diffs: Mapping[str, str | None]) -> str:
    sections = (f"## {label}\n\n{_section(diff)}" for label, diff in diffs.items())
    return "# Score sheet\n\nOne section for each diff of this folder.\n\n" + "\n".join(sections)


def _labelled(tasks: Mapping[str, Task], seed: int) -> dict[str, Cell]:
    """Every cell of a campaign under its label: letters in the order that `seed` gives."""
    cells = {cell.name: cell for cell in (Cell(task, route) for task in tasks for route in ROUTES)}
    ordered = [cells[name] for name in by_digest(tuple(cells), f"{seed}:blind")]
    return dict(zip(string.ascii_uppercase, ordered, strict=False))


def write_blind_diffs(state: Path, seed: int) -> list[str]:
    """In `state/blind/`, one diff per cell under its label and the score sheet; which cell has
    which label goes to `state/blind-cells.json`, apart from what the person reads.

    A kept run is in `state/runs/<cell>/`. A sheet that is there may be filled in: Refused, and
    nothing is written. The sheet is written last, so a call that broke off can be repeated. A run
    that cannot be read gets a page that says so; what to say of each such run is returned, by its
    cell and never by its label.
    """
    blind = state / "blind"
    sheet = blind / "sheet.md"
    if sheet.exists():
        raise Refused(f"{sheet} is there and may be filled in: move it away to write it anew")
    tasks = {task.name: task for task in load_tasks()}
    labelled = _labelled(tasks, seed)
    diffs: dict[str, str | None] = {}
    unread = []
    for label, cell in labelled.items():
        bundle = state / "runs" / cell.name / "result.bundle"
        try:
            diffs[label] = _readable_diff(tasks[cell.task], bundle if bundle.is_file() else None)
        except ERRORS as error:
            diffs[label] = None
            unread.append(f"{cell.name}: no blind diff: {why_unread(error)}")
    blind.mkdir(exist_ok=True)
    for label, diff in diffs.items():  # in the order of the labels, which says nothing
        page = _page(label, tasks[labelled[label].task], diff)
        (blind / f"{label}.diff").write_text(page, encoding="utf-8")
    cells = {label: cell.name for label, cell in labelled.items()}
    (state / "blind-cells.json").write_text(json.dumps(cells, indent=2) + "\n", encoding="utf-8")
    sheet.write_text(_sheet(diffs), encoding="utf-8")
    return sorted(unread)  # by cell: the order of the labels would say which is which
