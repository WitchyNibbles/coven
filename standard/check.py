"""coven's quality check, copied into project repos. Standard library only."""

from __future__ import annotations

import argparse
import functools
import importlib.machinery
import os
import shlex
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import CodeType, ModuleType
from typing import TYPE_CHECKING

# tomllib is imported where it is used, so an older Python still gets a receipt.
MINIMUM_PYTHON = (3, 11)

# The standard's version, the same literal in every module of it. It goes up whenever a name one
# module uses from another is added, removed, or changes meaning or signature.
STANDARD_VERSION = 8
# The siblings loaded when the check starts, in dependency order. check_ts.py loads only when a
# TypeScript project needs it, check_mod.py (which builds on it) only when a mod does, and
# check_parts.py only when the tests are split into parts.
EAGER = ("check_stages", "check_repo", "check_python")
SIBLING_PREFIX = "coven_"
# What loading a broken or stale sibling raises, its module code included. Anything else is a bug
# in the standard and keeps its traceback.
LOAD_ERRORS = (
    OSError,
    SyntaxError,
    ValueError,
    ImportError,
    NameError,
    AttributeError,
    TypeError,
    LookupError,
    RuntimeError,
)


class StandardMismatchError(ImportError):
    """A sibling's `STANDARD_VERSION` differs from this script's, or is missing."""


class _SourceOnlyLoader(importlib.machinery.SourceFileLoader):
    """Compiles the source on every load: never reads or writes `__pycache__`.

    Bytecode there (an unchecked-hash .pyc) would otherwise stand in for the source, and a cache
    written into the repo's `.coven/` would make the tree dirty.
    """

    def get_code(self, fullname: str) -> CodeType:
        path = self.get_filename(fullname)
        return self.source_to_code(self.get_data(path), path)


# This script's eager siblings by name, once they have loaded.
_EAGER: dict[str, ModuleType] = {}


def _load(name: str, needs: tuple[str, ...] = ()) -> ModuleType:
    """The sibling `<name>.py` next to this script, registered in sys.modules as `coven_<name>`.

    Next to the script's own path, symlinks not followed: a symlinked `.coven/check.py` is a
    settings problem, and it still uses the `.coven/` siblings. This script's own siblings are
    registered again first, so the one loaded now binds to them even when another copy of the
    standard loaded since. One registered from the same file is reused; one from another file is
    replaced. Raises FileNotFoundError when the file is missing, AttributeError when it lacks one
    of the functions it `needs`, and StandardMismatchError when it is from another version of the
    standard.
    """
    for loaded, module in _EAGER.items():
        sys.modules[SIBLING_PREFIX + loaded] = module
    key = SIBLING_PREFIX + name
    source = str(Path(__file__).absolute().with_name(f"{name}.py"))
    known = sys.modules.get(key)
    if known is not None and getattr(known, "__file__", None) == source:
        return known
    loader = _SourceOnlyLoader(key, source)
    fresh = ModuleType(key)
    fresh.__file__ = source
    # Registered while it runs, as an import does (a dataclass looks its module up there), and
    # put back as it was when it fails, so a broken or stale sibling is never left registered.
    sys.modules[key] = fresh
    try:
        loader.exec_module(fresh)
        _check_usable(name, fresh, needs)
    except BaseException:
        if known is None:
            del sys.modules[key]
        else:
            sys.modules[key] = known
        raise
    return fresh


def _check_usable(name: str, module: ModuleType, needs: tuple[str, ...]) -> None:
    """Raises when the sibling cannot be used.

    AttributeError when it lacks a function it needs, then StandardMismatchError when it is from
    another version of the standard.
    """
    for function in needs:
        if not callable(getattr(module, function, None)):
            raise AttributeError(f"{name}.py has no {function}")
    if getattr(module, "STANDARD_VERSION", None) != STANDARD_VERSION:
        raise StandardMismatchError(f"{name}.py is from another version of the standard")


def _load_problem(name: str, error: BaseException) -> str:
    """The setup error for a sibling that cannot be used."""
    # Spelled out, not check_repo.STANDARD_DIR: check_repo.py may be the file that failed.
    path = f".coven/{name}.py"
    if isinstance(error, StandardMismatchError):
        return f"{path}: from another version of the standard; re-run coven project"
    return f"{path}: cannot be loaded ({type(error).__name__}); re-run coven project"


def _load_eager() -> tuple[dict[str, ModuleType], str | None]:
    """The eager siblings by name, and the setup error of the first that cannot be used.

    Loading stops at that one; the error is None when every sibling loaded.
    """
    loaded: dict[str, ModuleType] = {}
    for name in EAGER:
        try:
            module = _load(name)
        except LOAD_ERRORS as error:
            return loaded, _load_problem(name, error)
        loaded[name] = module
    return loaded, None


_EAGER, LOAD_PROBLEM = _load_eager()

if TYPE_CHECKING:
    import check_parts
    import check_python
    import check_repo
    import check_stages
else:
    check_python = _EAGER.get("check_python")
    check_repo = _EAGER.get("check_repo")
    check_stages = _EAGER.get("check_stages")


def _yes_no(value: bool) -> str:
    return "yes" if value else "no"


def _receipt_head(mode: str, code: int, sha: str | None, dirty: bool) -> str:
    return f"CHECK {mode} exit={code} sha={sha or 'none'} dirty={_yes_no(dirty)}"


@dataclass
class Receipt:
    mode: str
    exit: int
    sha: str | None
    dirty: bool
    projects: int = 0
    settings: str = "fail"
    suppressions: int = 0
    # Vendored/generated files left out of scope (.gitattributes).
    skipped: int = 0
    format: str = "fail"
    lint: str = "fail"
    types: str = "fail"
    tests: int | str = "fail"
    coverage: str = "fail"
    # The commit changed lines are measured from: a 7-char sha, "none", or "-" in fast mode.
    base: str = "-"
    runner: str = "uv"
    error: str | None = None
    # How many parts ran the Python tests; None when this check ran them itself.
    parts: int | None = None

    @classmethod
    def setup_error(cls, mode: str, sha: str | None, dirty: bool, error: str) -> Receipt:
        return cls(mode, 2, sha, dirty, error=error)

    def line(self) -> str:
        head = _receipt_head(self.mode, self.exit, self.sha, self.dirty)
        if self.error is not None:
            return f'{head} error="{self.error}"'
        return (
            f"{head} projects={self.projects} settings={self.settings} "
            f"suppressions={self.suppressions} skipped={self.skipped} format={self.format} "
            f"lint={self.lint} types={self.types} tests={self.tests} coverage={self.coverage} "
            f"base={self.base} runner={self.runner}"
            f"{'' if self.parts is None else f' parts={self.parts}'}"
        )


@dataclass
class PartReceipt:
    """The receipt of one part of the tests: it has no field that only a full check can fill."""

    exit: int
    sha: str | None
    dirty: bool
    split: check_parts.Split
    tests: str  # how many passed, over all the projects
    of: str  # how many the projects have
    runner: str

    def line(self) -> str:
        return (
            f"{_receipt_head('part', self.exit, self.sha, self.dirty)} part={self.split} "
            f"tests={self.tests} of={self.of} runner={self.runner}"
        )


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="check.py", description="coven quality check.")
    modes = parser.add_subparsers(dest="mode", required=True)
    fast = modes.add_parser("fast", help="format, lint, types and the named tests")
    fast.add_argument("paths", nargs="*", metavar="TEST_PATH")
    full = modes.add_parser("full", help="everything, plus changed-line coverage")
    full.add_argument(
        "--base",
        default=None,
        help="ref to diff against (default: where HEAD left the default branch)",
    )
    full.add_argument(
        "--parts", metavar="N", help="take the Python tests from N parts that ran already"
    )
    full.add_argument(
        "--from", dest="parts_from", metavar="DIR", help="the folder that holds the parts' records"
    )
    part = modes.add_parser("part", help="one part of the Python tests of a full check")
    part.add_argument("split", metavar="K/N", help="which part (from 1), of how many (from 2)")
    part.add_argument("--out", required=True, metavar="DIR", help="where to leave the record")
    modes.add_parser("install", help="install every project's locked dependencies")
    args, extra = parser.parse_known_args(argv)
    if args.mode in ("full", "part", "install") and extra:
        parser.error(f"unrecognized arguments: {' '.join(extra)}")
    if args.mode == "fast":
        args.paths = [*args.paths, *extra]  # options among them are refused with a receipt
    return args


# `shard` (sharded CI runs) is not supported; it gets a setup-error receipt, not usage text.
REMOVED_MODE = "shard"


def _python_version_error() -> str | None:
    found = sys.version_info[:2]
    if found >= MINIMUM_PYTHON:
        return None
    need = ".".join(map(str, MINIMUM_PYTHON))
    rerun = ["uv", "run", "--no-project", "--python", f">={need}", "python", ".coven/check.py"]
    return (
        f"Python {need} or newer is needed (found {'.'.join(map(str, found))});"
        f" with uv: {shlex.join([*rerun, *sys.argv[1:]])}"
    )


NO_PROJECT = "no Python, TypeScript or Claude Code mod project found"
# pytest reads `@file` arguments as more options, so they are refused like `-` ones.
OPTION_PREFIXES = ("-", "@")


def _has_uv_lock(repo: Path, project: check_repo.Project) -> bool:
    """A `uv.lock` in the project's directory, or in the directory of a uv workspace above it."""
    if (project.root / "uv.lock").is_file():
        return True
    return any(
        (directory / "uv.lock").is_file() and _is_uv_workspace(directory)
        for directory in project.root.parents
        if directory.is_relative_to(repo)
    )


def _is_uv_workspace(directory: Path) -> bool:
    try:
        data = check_python.load_toml(directory / check_repo.PYPROJECT)
    except (OSError, check_python.toml_error(), UnicodeDecodeError):
        return False
    tool = check_python.table(data, "tool")
    return "workspace" in check_python.table(tool, "uv")


def _lock_problem(repo: Path, project: check_repo.Project) -> str | None:
    if project.kind == "python" and not _has_uv_lock(repo, project):
        return "no uv.lock (the standard supports uv projects)"
    if project.kind == "typescript" and project.manager is None:
        return "no lockfile"
    return None


def _owner(
    cwd: Path, projects: list[check_repo.Project], path: str
) -> tuple[check_repo.Project, str] | None:
    """The project a test path belongs to, and the path as seen from that project's root.

    The deepest project holding the path wins; where a Python and a TypeScript project share that
    directory, a script suffix decides. A `::node` part of a pytest id is kept.
    """
    name, separator, node = path.partition("::")
    target = Path(os.path.normpath(cwd / name))
    holding = [project for project in projects if target.is_relative_to(project.root)]
    if not holding:
        return None
    depth = max(len(project.root.parts) for project in holding)
    here = [project for project in holding if len(project.root.parts) == depth]
    prefer = ("typescript", "mod") if target.suffix in check_repo.TS_SUFFIXES else ("python",)
    project = next((p for p in here if p.kind in prefer), here[0])
    return project, target.relative_to(project.root).as_posix() + separator + node


def _routes(
    cwd: Path, projects: list[check_repo.Project], paths: list[str]
) -> dict[check_repo.Project, list[str]]:
    routes: dict[check_repo.Project, list[str]] = {}
    for path in paths:
        owner = _owner(cwd, projects, path)
        if owner is not None:
            routes.setdefault(owner[0], []).append(owner[1])
    return routes


def _setup_problem(
    repo: Path, cwd: Path, projects: list[check_repo.Project], args: argparse.Namespace
) -> str | None:
    """Why the checks cannot run here, or None when they can."""
    version = _python_version_error()
    if version is not None:
        return version
    paths = getattr(args, "paths", [])
    if any(path.startswith(OPTION_PREFIXES) for path in paths):
        return "test paths only, no pytest options"
    if not projects:
        return NO_PROJECT
    for project in projects:
        problem = _lock_problem(repo, project)
        if problem is not None:
            return check_repo.prefixed(check_repo.where(repo, project), problem)
    problem = _check_ts_problem(projects) or _typescript_problem(repo, projects, args.mode)
    problem = problem or _check_mod_problem(projects)
    if problem is not None:
        return problem
    if (
        any(project.kind == "python" for project in projects)
        and not check_stages.runner_override()
        and shutil.which("uv") is None
    ):
        return "uv not found on PATH"
    for path in paths:
        if _owner(cwd, projects, path) is None:
            return f"test path {path}: not inside a project"
    return None


def _typescript_problem(repo: Path, projects: list[check_repo.Project], mode: str) -> str | None:
    """Why the TypeScript projects cannot be checked here: a test runner or a program is missing.

    A missing check_ts.py is left to the stages, which fail and say to re-install.
    """
    typescript = [project for project in projects if project.kind == "typescript"]
    if not typescript:
        return None
    try:
        module = load_ts()
    except FileNotFoundError:
        return None
    for project in typescript:
        if module.test_runner(project.root) is None:
            return check_repo.prefixed(check_repo.where(repo, project), module.NO_TEST_RUNNER)
    if shutil.which("node") is None:
        return "node not found on PATH"
    for project in typescript:
        if project.manager == "bun" and shutil.which("bunx") is None:
            return check_repo.prefixed(check_repo.where(repo, project), "bunx not found on PATH")
    if mode == "full" and not check_stages.runner_override() and shutil.which("uvx") is None:
        return "uvx not found on PATH (full mode measures changed lines with diff-cover)"
    return None


def _repo_root(cwd: Path, mode: str) -> Path | Receipt:
    """The git work tree's top directory, or a setup-error receipt when there is none."""
    if shutil.which("git") is None:
        return Receipt.setup_error(mode, None, False, "git not found on PATH")
    inside = check_repo.git(cwd, "rev-parse", "--is-inside-work-tree")
    top = check_repo.git(cwd, "rev-parse", "--show-toplevel").stdout.strip()
    if inside.returncode != 0 or inside.stdout.strip() != "true" or not top:
        return Receipt.setup_error(mode, None, False, "not inside a git work tree")
    return Path(top)


def _base_field(root: Path, mode: str, base: str | None) -> str:
    if mode == "fast":
        return "-"
    return check_repo.short(root, base) if base is not None else "none"


def fold_ok(values: list[str]) -> str:
    """`fail` when any project failed the stage; `n/a` when none has the stage (mods only); else `ok`."""
    if "fail" in values:
        return "fail"
    return "n/a" if values and all(value == "n/a" for value in values) else "ok"


def fold_tests(values: list[str]) -> str:
    """The sum of the projects' test counts; `fail` when any project failed."""
    return "fail" if "fail" in values else str(sum(int(value) for value in values))


def fold_coverage(values: list[str]) -> str:
    """`fail` if any project failed, else the lowest percentage.

    Without percentages it is `n/a` only if every project said so, else `skip`.
    """
    if "fail" in values:
        return "fail"
    percentages = [int(value) for value in values if value.isdigit()]
    if percentages:
        return str(min(percentages))
    return "n/a" if all(value == "n/a" for value in values) else "skip"


CHECK_TS = "check_ts.py"


def _ts_missing() -> str:
    # A function, not a constant: check_repo may not have loaded when this script starts.
    return f"{check_repo.STANDARD_DIR}/{CHECK_TS} is missing (re-run coven project)"


@functools.cache
def load_ts() -> ModuleType:
    """The TypeScript module that sits next to this script (loaded once, see `_load`).

    Raises FileNotFoundError when `.coven/` has check.py without it; any other exception means
    it cannot be used.
    """
    return _load("check_ts", needs=("suppression_lines", "settings_problems"))


def _ts_load_problem(*, missing_fails: bool) -> str | None:
    """Why check_ts.py cannot be used; a missing file only when `missing_fails`."""
    try:
        load_ts()
    except FileNotFoundError:
        return _ts_missing() if missing_fails else None
    except LOAD_ERRORS as error:
        return _load_problem("check_ts", error)
    return None


def _check_ts_problem(projects: list[check_repo.Project]) -> str | None:
    """Why check_ts.py cannot be used, when a TypeScript project needs it.

    A missing file is left to the stages, which fail and say to re-install.
    """
    if not any(project.kind == "typescript" for project in projects):
        return None
    return _ts_load_problem(missing_fails=False)


CHECK_MOD = "check_mod.py"


@functools.cache
def load_mod() -> ModuleType:
    """The mod module that sits next to this script (loaded once, see `_load`), and `check_ts`.

    check_mod.py uses check_ts.py, so that one is loaded first and registered again as this
    script's own. Raises FileNotFoundError when either file is missing; its `filename` says which.
    """
    sys.modules[SIBLING_PREFIX + "check_ts"] = load_ts()
    return _load("check_mod", needs=("mod_stages",))


def _mod_load_problem() -> str | None:
    """Why check_mod.py cannot be used; run after check_ts.py loaded, so a missing file is its own."""
    try:
        load_mod()
    except FileNotFoundError:
        return f"{check_repo.STANDARD_DIR}/{CHECK_MOD} is missing (re-run coven project)"
    except LOAD_ERRORS as error:
        return _load_problem("check_mod", error)
    return None


def _check_mod_problem(projects: list[check_repo.Project]) -> str | None:
    """Why the mod modules or Claude Code cannot be used, when the repo has a mod.

    The standard fails, never skips, on a missing tool: `claude` is looked for even when no
    test of the mod is named.
    """
    if not any(project.kind == "mod" for project in projects):
        return None
    problem = _ts_load_problem(missing_fails=True) or _mod_load_problem()
    if problem is None and shutil.which("claude") is None:
        return "claude not found on PATH"
    return problem


CHECK_PARTS = "check_parts.py"


@functools.cache
def load_parts() -> ModuleType:
    """The module of the tests' parts that sits next to this script (loaded once, see `_load`).

    Raises FileNotFoundError when `.coven/` has check.py without it.
    """
    return _load("check_parts", needs=("parse_split", "read_joined"))


def _check_parts_problem() -> str | None:
    """Why check_parts.py cannot be used."""
    try:
        load_parts()
    except FileNotFoundError:
        return f"{check_repo.STANDARD_DIR}/{CHECK_PARTS} is missing (re-run coven project)"
    except LOAD_ERRORS as error:
        return _load_problem("check_parts", error)
    return None


def _missing_ts_stages(
    project: check_repo.Project, projects: list[check_repo.Project]
) -> check_stages.Stages:
    """A TypeScript project's stages when check_ts.py is missing: each fails and says so."""
    files = check_repo.TsFiles.of(project, projects)
    missing = _ts_missing()
    for problem in [missing, *check_repo.framework_problems(files)]:
        print(f"settings: {problem}")
    print(missing)
    failed: check_stages.Outcome = ("fail", False)
    return check_stages.Stages(
        failed, (0, False), failed, failed, failed, failed, failed, files.skipped_count()
    )


def _typescript_stages(
    project: check_repo.Project,
    run: check_stages.Run,
    projects: list[check_repo.Project],
    paths: list[str],
    out: Path,
) -> check_stages.Stages:
    """A TypeScript project's stages, run by check_ts.py; they fail when it is missing."""
    try:
        module = load_ts()
    except FileNotFoundError:
        return _missing_ts_stages(project, projects)
    stages: check_stages.Stages = module.typescript_stages(project, run, projects, paths, out)
    return stages


def _mod_stages(
    project: check_repo.Project,
    projects: list[check_repo.Project],
    run: check_stages.Run,
    paths: list[str],
) -> check_stages.Stages:
    """A mod's stages. Its tests run whole, in full mode or when fast names a path inside it."""
    stages: check_stages.Stages = load_mod().mod_stages(
        project, projects, run, run_tests=run.mode == "full" or bool(paths)
    )
    return stages


def _repo_settings(repo: Path, projects: list[check_repo.Project], base: str | None) -> bool:
    """Print the settings problems of the repo as a whole; whether there were none.

    `base` is known only in full mode; it is what the branch's commit messages are read from.
    """
    listing = check_repo.listing(repo)
    problems = [
        *check_repo.repo_problems(repo, listing),
        *check_repo.outside_problems(repo, projects, listing),
        *check_repo.attribution_problems(repo, base),
    ]
    for problem in problems[: check_stages.TAIL_LINES]:
        print(f"settings: {problem}")
    if len(problems) > check_stages.TAIL_LINES:
        print(f"settings: and {len(problems) - check_stages.TAIL_LINES} more")
    return not problems


def _runner(joined: check_parts.Joined | None = None) -> str:
    """The receipt's `runner`: `override` when this check or a part it joins replaced uv."""
    replaced = check_stages.runner_override() or (joined is not None and joined.override())
    return "override" if replaced else "uv"


def _run_stages(
    repo: Path,
    cwd: Path,
    projects: list[check_repo.Project],
    args: argparse.Namespace,
    state: check_repo.GitState,
) -> Receipt:
    requested = getattr(args, "base", None) or None
    base = check_repo.resolve_base(repo, requested) if args.mode == "full" else None
    routes = _routes(cwd, projects, getattr(args, "paths", []))
    repo_ok = _repo_settings(repo, projects, base)
    results = []
    joined = _joined(repo, cwd, projects, args)
    run = check_stages.Run(repo, args.mode, base, joined)
    with tempfile.TemporaryDirectory(prefix="coven-check-") as tmp:
        for index, project in enumerate(projects):
            where = check_repo.where(repo, project)
            if len(projects) > 1:
                print(f"=== {where} ({project.kind}) ===")
            paths = routes.get(project, [])
            out = Path(tmp) / str(index)
            if project.kind == "python":
                results.append(
                    check_python.python_stages(project, run, paths, out / "coverage.xml")
                )
            elif project.kind == "mod":
                results.append(_mod_stages(project, projects, run, paths))
            else:
                results.append(_typescript_stages(project, run, projects, paths, out))
            if len(projects) > 1:  # each project's own results, before they are folded together
                print(f"{where} ({project.kind}): {results[-1].summary()}")
    passed = repo_ok and all(stages.passed() for stages in results)
    return Receipt(
        mode=args.mode,
        exit=0 if passed else 1,
        sha=state.sha,
        dirty=state.dirty or (joined is not None and joined.dirty()),
        projects=len(projects),
        settings=fold_ok([r.settings[0] for r in results] + ([] if repo_ok else ["fail"])),
        suppressions=sum(r.suppressions[0] for r in results),
        skipped=sum(r.skipped for r in results),
        format=fold_ok([r.format[0] for r in results]),
        lint=fold_ok([r.lint[0] for r in results]),
        types=fold_ok([r.types[0] for r in results]),
        tests=fold_tests([r.tests[0] for r in results]),
        coverage=fold_coverage([r.coverage[0] for r in results]),
        base=_base_field(repo, args.mode, base),
        runner=_runner(joined),
        parts=None if joined is None else joined.parts,
    )


PARTS_RULE = "a part is K/N, with N from 2 and K from 1 to N"
NO_PYTHON_PROJECT = "no Python project found: there are no tests to split"


def _out_problem(out: Path) -> str | None:
    """Make the folder of the part's record; why it cannot be used, or None."""
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        return f"--out cannot be made ({type(error).__name__})"
    if any(out.glob(load_parts().RECORD_GLOB)):
        return "--out holds the record of a part already"
    return None


def _part_problem(
    repo: Path, cwd: Path, python: list[check_repo.Project], args: argparse.Namespace
) -> str | None:
    """Why this part of the tests cannot run here; `args.out` is an empty folder when it can."""
    problem = _python_version_error() or _check_parts_problem()
    if problem is None and load_parts().parse_split(args.split) is None:
        problem = PARTS_RULE
    if problem is None and not python:
        problem = NO_PYTHON_PROJECT
    if problem is None and _full_sha(repo) is None:
        problem = "a part needs a commit to name in its record"
    return problem or _setup_problem(repo, cwd, python, args) or _out_problem(cwd / args.out)


def _join_problem(python: list[check_repo.Project], args: argparse.Namespace) -> str | None:
    """Why the parts `full` names cannot be joined, or None; also None when it names none."""
    if args.mode != "full" or (args.parts is None and args.parts_from is None):
        return None
    if args.parts is None or args.parts_from is None:
        return "--parts and --from go together"
    problem = _python_version_error() or _check_parts_problem()
    if problem is not None:
        return problem
    if load_parts().parse_split(f"1/{args.parts}") is None:
        return "--parts is a whole number from 2"
    return None if python else NO_PYTHON_PROJECT


def _joined(
    repo: Path, cwd: Path, projects: list[check_repo.Project], args: argparse.Namespace
) -> check_parts.Joined | None:
    """The parts that stand for the Python tests of this check, when it names some."""
    if getattr(args, "parts", None) is None:
        return None
    python = [check_repo.where(repo, project) for project in projects if project.kind == "python"]
    joined: check_parts.Joined = load_parts().read_joined(
        cwd / args.parts_from, _full_sha(repo) or "none", int(args.parts), python
    )
    return joined


def _full_sha(repo: Path) -> str | None:
    head = check_repo.git(repo, "rev-parse", "HEAD")
    return head.stdout.strip() if head.returncode == 0 else None


def _project_part(
    project: check_repo.Project, split: check_parts.Split, index: int, tmp: Path
) -> tuple[check_parts.Collected | None, check_parts.ProjectPart | None]:
    """Run the project's tests of this part: what it collected, and its entry in the record.

    The entry is None when the run failed. After a good run its coverage data lies in the folder
    `tmp`, under the name the entry gives.
    """
    parts = load_parts()
    work = tmp / f"work-{index}"
    work.mkdir()
    notes = work / "collected"
    env = parts.plugin_env(work / "plugin")
    ran = check_python.part_tests(project, parts.plugin_args(split, notes), env, work)
    if ran is None:
        return None, None
    collected = None
    try:
        collected = parts.read_collected(notes)
    except ValueError as error:
        print(f"tests: {error}")
    passed = check_python.part_passed(*ran, collected)
    if passed is None or collected is None:
        return collected, None
    data = check_python.part_data(work)
    name = digest = None
    if data.is_file():
        name, digest = parts.data_name(split, index), parts.file_digest(data)
        shutil.move(data, tmp / name)
    return collected, parts.ProjectPart(
        collected.total, collected.digest, collected.kept, passed, name, digest
    )


def _leave_record(record: check_parts.Record, tmp: Path, out: Path) -> None:
    """Put the part's coverage data and then its record into `out`."""
    for entry in record.projects.values():
        if entry.data is not None:
            shutil.copyfile(tmp / entry.data, out / entry.data)
    load_parts().write_record(out, record)


def _run_part(
    repo: Path,
    python: list[check_repo.Project],
    split: check_parts.Split,
    out: Path,
    state: check_repo.GitState,
) -> PartReceipt:
    """Run one part of every Python project's tests; leave its record in `out` if all passed."""
    sha = _full_sha(repo) or ""  # before the tests, which could commit
    runner = _runner()
    entries: dict[str, check_parts.ProjectPart] = {}
    totals: list[int | None] = []
    with tempfile.TemporaryDirectory(prefix="coven-check-") as tmp:
        for index, project in enumerate(python):
            where = check_repo.where(repo, project)
            if len(python) > 1:
                print(f"=== {where} ({project.kind}) ===")
            collected, entry = _project_part(project, split, index, Path(tmp))
            totals.append(None if collected is None else collected.total)
            if entry is not None:
                entries[where] = entry
        green = len(entries) == len(python)
        passed = sum(entry.passed for entry in entries.values())
        if green and not passed:
            print(
                f"tests: part {split} ran no test; every part needs one that passes, so use fewer "
                "parts or none (in CI: lower check-parts under [tool.coven], or remove it)"
            )
        elif green:
            record = load_parts().Record(sha, state.dirty, runner, split.part, split.parts, entries)
            _leave_record(record, Path(tmp), out)
    known = [total for total in totals if total is not None]
    return PartReceipt(
        exit=0 if green and passed else 1,
        sha=state.sha,
        dirty=state.dirty,
        split=split,
        tests=str(passed) if green else "fail",
        of=str(sum(known)) if len(known) == len(python) else "fail",
        runner=runner,
    )


def _install_commands(
    repo: Path, projects: list[check_repo.Project]
) -> tuple[list[tuple[check_repo.Project, list[str]]], str | None]:
    """Per project, the command that installs its lockfile; or why nothing can be installed.

    A mod has no lockfile: its command is empty.
    """
    problem = _python_version_error()
    if problem is None and not projects:
        problem = NO_PROJECT
    for project in projects:
        lock = _lock_problem(repo, project)
        if problem is None and lock is not None:
            problem = check_repo.prefixed(check_repo.where(repo, project), lock)
    problem = problem or _check_ts_problem(projects)
    if problem is not None:
        return [], problem
    commands: list[tuple[check_repo.Project, list[str]]] = []
    for project in projects:
        if project.kind == "mod":
            commands.append((project, []))
            continue
        if project.kind == "python":
            command = ["uv", "sync", "--locked"]
        else:
            try:
                command = load_ts().install_command(project.root, project.manager).split()
            except FileNotFoundError:
                return [], _ts_missing()
        if shutil.which(command[0]) is None:
            return [], check_repo.prefixed(
                check_repo.where(repo, project), f"{command[0]} not found on PATH"
            )
        commands.append((project, command))
    return commands, None


def install(cwd: Path) -> int:
    """Install every project's locked dependencies: one line per project.

    Exit 0 when every install worked, 1 when one failed, 2 when nothing could start (a missing
    tool or lockfile is found before anything is installed).
    """
    found = _repo_root(cwd, "install")
    if isinstance(found, Receipt):
        print(f'install: error="{found.error}"')
        return 2
    commands, problem = _install_commands(found, check_repo.discover(found))
    if problem is not None:
        print(f'install: error="{problem}"')
        return 2
    failed = False
    for project, command in commands:
        if not command:
            print(
                f"install {check_repo.where(found, project)} ({project.kind}): nothing to install"
            )
            continue
        line = f"install {check_repo.where(found, project)} ({project.kind}): {' '.join(command)}"
        try:
            done = check_stages.run_group(command, cwd=project.root, stage="install")
            code, output = done.returncode, done.stdout + done.stderr
        except OSError as error:
            code, output = 127, f"{command[0]}: {error}"
        print(f"{line} -> {'ok' if code == 0 else f'failed (exit {code})'}")
        if code != 0:
            check_stages.show_tail("install", output)
            failed = True
    return 1 if failed else 0


def _receipt_for(cwd: Path, args: argparse.Namespace) -> Receipt | PartReceipt:
    """Run the requested checks: their receipt, or the setup error that kept them from running."""
    found = _repo_root(cwd, args.mode)
    if isinstance(found, Receipt):
        return found
    # Read before any stage: the tools write caches that flip `dirty`.
    state = check_repo.git_state(found)
    projects = check_repo.discover(found)
    python = [project for project in projects if project.kind == "python"]
    if args.mode == "part":
        problem = _part_problem(found, cwd, python, args)
    else:
        problem = _join_problem(python, args) or _setup_problem(found, cwd, projects, args)
    if problem:
        return Receipt.setup_error(args.mode, state.sha, state.dirty, problem)
    if args.mode == "part":
        split = load_parts().parse_split(args.split)
        return _run_part(found, python, split, cwd / args.out, state)
    return _run_stages(found, cwd, projects, args, state)


def _refuse_removed_mode(cwd: Path, mode: str) -> int:
    """Answer a mode this standard does not have with a setup-error receipt, not argparse usage."""
    found = _repo_root(cwd, mode)
    if isinstance(found, Receipt):
        receipt = found
    else:
        state = check_repo.git_state(found)
        error = f"{mode} mode does not exist (modes: fast, full, part, install)"
        receipt = Receipt.setup_error(mode, state.sha, state.dirty, error)
    print(receipt.line())
    return receipt.exit


def _refuse(mode: str, error: str) -> int:
    """Say why nothing ran, in the form of `mode` (a line for install, a receipt otherwise)."""
    if mode == "install":
        print(f'install: error="{error}"')
    else:
        print(Receipt.setup_error(mode, None, False, error).line())
    return 2


def main(argv: list[str] | None = None) -> int:
    given = sys.argv[1:] if argv is None else argv
    if given[:1] == [REMOVED_MODE]:
        try:
            return _refuse_removed_mode(Path.cwd(), REMOVED_MODE)
        except check_repo.GitStopped as error:
            return _refuse(REMOVED_MODE, str(error))
    args = _parse(argv)
    if LOAD_PROBLEM:
        return _refuse(args.mode, LOAD_PROBLEM)
    problem = check_stages.timeout_problem()
    if problem:
        return _refuse(args.mode, problem)
    cwd = Path.cwd()
    try:
        if args.mode == "install":
            return install(cwd)
        receipt = _receipt_for(cwd, args)
    except check_repo.GitStopped as error:
        # A git call that did not finish says nothing: no receipt may be built on its silence.
        return _refuse(args.mode, str(error))
    if isinstance(receipt, Receipt) and receipt.skipped:
        print(f"note: {receipt.skipped} vendored/generated files skipped (.gitattributes)")
    if check_stages.runner_override():
        print(
            f"note: {check_stages.RUNNER_ENV}={check_stages.runner_override()} "
            "replaces uv run --frozen"
        )
    print(receipt.line())
    return receipt.exit


if __name__ == "__main__":
    raise SystemExit(main())
