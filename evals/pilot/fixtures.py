"""The pilot's tasks: their files, the repo each starts from, and the hidden checks that judge it.

A task is a folder of `tasks/`, and its checks are `checks/<name>.py`. The folder holds
`task.json`, the messages `text-1.md`, `text-2.md`..., and the trees `start/`, `wip/` (only when
the start branch is not main), `good/`, laid over the start, and `bad/<name>/`, laid over `good/`.
Every file of a tree has an extra `.txt`, so no tool takes it for coven's code.

A check and a run of tests execute an agent's code, so each happens in a box of its own, on fresh
copies, and on plain folders: no git runs on what an agent wrote. A box that fails before it gets to
that code raises `BoxError`: it says nothing about the code.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import json
import secrets
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from scratch import GIT_OPTIONS, SetupError, git

from pilot.box import PYTHON, BoxError, run_boxed
from pilot.checks.runner import LOADED, STARTED

TASKS: Final = Path(__file__).with_name("tasks")
CHECKS: Final = Path(__file__).with_name("checks")
RESULT_BRANCH: Final = "pilot/result"
TREE_SUFFIX: Final = ".txt"  # on every file of a task's trees
HIDDEN: Final = "hidden"  # the checks' folder in a box, a name no artifact's package has
CHECK_SECONDS: Final = 60.0
ERROR_TAIL: Final = 500  # the bytes of a box's stderr that a BoxError quotes


@dataclass(frozen=True)
class Task:
    name: str
    kind: str
    folder: Path
    texts: tuple[str, ...]  # text-1.md, text-2.md ...: one message each
    start_branch: str  # "main", or the unfinished branch of the resume task
    allowed: tuple[str, ...]  # globs the task may change
    checks: tuple[str, ...]
    critical: tuple[str, ...]
    bad: Mapping[str, tuple[str, ...]]  # bad solution -> exactly the checks it fails


# Loading


def _text(file: Path, field: str, value: object) -> str:
    if not isinstance(value, str) or not value:
        raise SetupError(f"{file}: {field} must be a text")
    return value


def _names(file: Path, field: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise SetupError(f"{file}: {field} must be a list of texts")
    return tuple(str(item) for item in value)


def _fields(file: Path) -> dict[str, object]:
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SetupError(f"{file} cannot be read as JSON: {error}") from error
    if not isinstance(data, dict):
        raise SetupError(f"{file} must hold a JSON object")
    for field in ("kind", "start_branch", "allowed", "checks", "critical", "bad"):
        if field not in data:
            raise SetupError(f"{file}: {field} is missing")
    return data


def _written_checks(file: Path, task: str) -> set[str]:
    try:
        module = importlib.import_module(f"pilot.checks.{task}")
    except ModuleNotFoundError as error:
        raise SetupError(f"{file}: checks cannot be loaded: {error}") from error
    return {name.removeprefix("check_") for name in vars(module) if name.startswith("check_")}


def _bad_solutions(file: Path, value: object, checks: Sequence[str]) -> dict[str, tuple[str, ...]]:
    if not isinstance(value, dict):
        raise SetupError(f"{file}: bad must be an object")
    bad = {str(name): _names(file, "bad", failed) for name, failed in value.items()}
    folders = {folder.name for folder in file.parent.glob("bad/*") if folder.is_dir()}
    if unmatched := sorted(folders ^ set(bad)):
        raise SetupError(f"{file}: bad and the folders of bad/ differ in {unmatched}")
    if unknown := sorted({check for failed in bad.values() for check in failed} - set(checks)):
        raise SetupError(f"{file}: bad names checks that checks does not: {unknown}")
    return bad


def _texts(folder: Path) -> tuple[str, ...]:
    found = {file.name for file in folder.glob("text-*.md")}
    wanted = [f"text-{number}.md" for number in range(1, len(found) + 1)]
    if not found or found != set(wanted):
        raise SetupError(f"{folder} needs text-1.md, and then text-2.md and so on without a gap")
    return tuple((folder / name).read_text(encoding="utf-8").strip() for name in wanted)


def load_task(folder: Path) -> Task:
    """The task of `folder`; SetupError names what is wrong with it."""
    file = folder / "task.json"
    data = _fields(file)
    start_branch = _text(file, "start_branch", data["start_branch"])
    if (folder / "wip").is_dir() != (start_branch != "main"):
        raise SetupError(f"{file}: start_branch is main without wip/, another branch with it")
    checks = _names(file, "checks", data["checks"])
    if unmatched := sorted(set(checks) ^ _written_checks(file, folder.name)):
        raise SetupError(f"{file}: checks and the check_ functions differ in {unmatched}")
    critical = _names(file, "critical", data["critical"])
    if unknown := sorted(set(critical) - set(checks)):
        raise SetupError(f"{file}: critical names checks that checks does not: {unknown}")
    return Task(
        name=folder.name,
        kind=_text(file, "kind", data["kind"]),
        folder=folder,
        texts=_texts(folder),
        start_branch=start_branch,
        allowed=_names(file, "allowed", data["allowed"]),
        checks=checks,
        critical=critical,
        bad=_bad_solutions(file, data["bad"], checks),
    )


def load_tasks() -> tuple[Task, ...]:
    return tuple(load_task(folder) for folder in sorted(TASKS.iterdir()) if folder.is_dir())


def task_digest(task: Task) -> str:
    """Of the files of the task and of its checks: what a run of a campaign is asked, what it starts
    from and what it is scored by."""
    checks = (f"{task.name}.py", "__init__.py", "asserts.py", "runner.py")
    files = [path for path in sorted(task.folder.rglob("*")) if path.is_file()]
    digest = hashlib.sha256()
    for file in (*files, *(CHECKS / name for name in checks)):
        data = file.read_bytes()
        where = file.relative_to(TASKS.parent).as_posix()
        digest.update(f"{where}\0{len(data)}\0".encode() + data)
    return digest.hexdigest()


# The repo


def _lay(tree: Path, folder: Path) -> None:
    """Put the files of `tree` over those of `folder`, without the extra ending."""
    for file in sorted(tree.rglob("*")):
        if file.is_dir():
            continue
        if file.suffix != TREE_SUFFIX:
            raise SetupError(f"{file} has no {TREE_SUFFIX} at its end, as every file of a tree has")
        place = folder / file.relative_to(tree).with_suffix("")
        place.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, place)


def _commit(folder: Path, trees: Sequence[Path], message: str) -> None:
    for tree in trees:
        _lay(tree, folder)
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", message)


def build_repo(task: Task, folder: Path, *, solution: str | None = None) -> None:
    """The repo the task starts from, made at `folder`: main, and the task's unfinished branch.

    With `solution`, "good" or the name of a bad one, it is committed on `pilot/result` over the
    start branch and left checked out. Without one, main is checked out.
    """
    if solution not in (None, "good", *task.bad):
        raise SetupError(f"{task.name} has no solution {solution!r}")
    folder.mkdir(parents=True)
    git(folder, "init", "-q")
    for setting in GIT_OPTIONS[1::2]:  # the identity of `git` here, for who commits later
        if setting.startswith("user."):
            git(folder, "config", *setting.split("=", 1))
    _commit(folder, [task.folder / "start"], "Start")
    if task.start_branch != "main":
        git(folder, "checkout", "-q", "-b", task.start_branch)
        _commit(folder, [task.folder / "wip"], "Work in progress")
    if solution is None:
        git(folder, "checkout", "-q", "main")
        return
    git(folder, "checkout", "-q", "-b", RESULT_BRANCH)
    trees = [task.folder / "good"]
    if solution != "good":
        trees.append(task.folder / "bad" / solution)
    _commit(folder, trees, "Solution")


# The boxes


@contextlib.contextmanager
def _box_root() -> Iterator[Path]:
    """A new root for one box, with the checks in it: nothing an earlier box did is there."""
    with tempfile.TemporaryDirectory(prefix="coven-pilot-box-") as folder:
        root = Path(folder).resolve()
        shutil.copytree(CHECKS, root / HIDDEN, ignore=shutil.ignore_patterns("__pycache__"))
        yield root


def _copy(tree: Path, place: Path, *, without: Sequence[str] = ()) -> None:
    """`tree` at `place`, without `.git` and without the entries of its top folder in `without`.

    Links stay links: an agent wrote the tree, and following one would take a file of the host
    into the box.
    """

    def left_out(folder: str, names: list[str]) -> set[str]:
        unwanted = (".git", *without) if Path(folder) == tree else (".git",)
        return set(names).intersection(unwanted)

    shutil.copytree(tree, place, symlinks=True, ignore=left_out)


def _report(
    root: Path, cwd: Path, words: Sequence[str], seconds: float, *, ready: str
) -> tuple[str | None, bool]:
    """What the runner reported from a box of `root`, and whether the box was cut at its time limit.
    The report is None when it was cut, or the artifact's code kept the runner from reporting.

    `ready` is the line the runner writes before that code runs, out of its reach. A box that ends
    without it never got there: BoxError.
    """
    word = secrets.token_hex(16)
    environment = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "HOME": str(root),
        "TMPDIR": str(root / "tmp"),
    }
    try:
        done = run_boxed(
            root,
            cwd,
            [PYTHON, "-I", str(root / HIDDEN / "runner.py"), *words],
            env=environment,
            timeout=seconds,
            stdin=f"{word}\n".encode(),
        )
        output, errors, end = done.stdout, done.stderr, f"exited with {done.returncode}"
        finished = True
    except subprocess.TimeoutExpired as error:
        output, errors = error.output or b"", error.stderr or b""
        end, finished = f"ran past {seconds:g} s", False
    if ready.encode() not in output:
        tail = errors[-ERROR_TAIL:].decode(errors="replace").strip()
        raise BoxError(f"the box {end} before it got to the artifact's code: {tail}")
    _, marker, after = output.partition(f"\n{word} ".encode())
    report = after.partition(b"\n")[0].decode() if finished and marker else None
    return report, not finished


def _passes(task: Task, check: str, artifact: Path, start: Path, seconds: float) -> bool | None:
    with _box_root() as root:
        _copy(artifact, root / "artifact")
        _copy(start, root / "start")
        words = ["check", task.name, f"check_{check}"]
        words += [str(root / "artifact"), str(root / "start")]
        report, cut = _report(root, root / "artifact", words, seconds, ready=LOADED)
    return None if cut else report is not None


def run_checks(
    task: Task, artifact: Path, start: Path, *, seconds: float = CHECK_SECONDS
) -> dict[str, bool | None]:
    """Each hidden check of `task` on the tree `artifact`, `start` being the tree it came from:
    whether it passed, or None when it was cut at its time limit.

    A check gets `seconds`, and a box and copies of both trees of its own.
    """
    return {check: _passes(task, check, artifact, start, seconds) for check in task.checks}


def run_tests(tree: Path, tests: Path, *, seconds: float = CHECK_SECONDS) -> dict[str, bool]:
    """The unittest tests of the folder `tests` on a copy of `tree`: test id -> whether it passed.

    `tests` takes the place of the tree's own `tests/`. An id that is not in the result did not
    pass: a skipped test has none, and the result is empty when `tests` is no folder or a link,
    and when the run does not get to its end in `seconds`.
    """
    if tests.is_symlink() or not tests.is_dir():
        return {}
    with _box_root() as root:
        _copy(tree, root / "tree", without=("tests",))
        _copy(tests, root / "tree" / "tests")
        words = ["tests", str(root / "tree")]
        report, _ = _report(root, root / "tree", words, seconds, ready=STARTED)
    passed: dict[str, bool] = {} if report is None else json.loads(report)
    return passed
