"""The repo as git sees it, for coven's quality check. Standard library only.

What is listed and in scope, which projects exist, where the base commit is, and the settings that
belong to the repo rather than a project. Copied next to `check.py`, which loads it.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    import check_stages
else:
    check_stages = importlib.import_module("coven_check_stages")

# The standard's version: the same in every module of it (check.py refuses a mismatch).
STANDARD_VERSION = 7

# A `git` call of the check ends within this many seconds (`ls-files` and `status` on a very large
# tree take a few seconds). The call is stopped after it, and the check ends with a setup error.
GIT_TIMEOUT = 120.0


class GitStopped(RuntimeError):
    """A `git` call ran past `GIT_TIMEOUT` and was stopped; the message names the call."""


def _run_git(
    argv: Sequence[str],
    root: Path,
    stage: str,
    *,
    env: Mapping[str, str] | None = None,
    input: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run `git` for the check: stdin from /dev/null (or `input`), its own session, `GIT_TIMEOUT`,
    the group killed after. Raises GitStopped on a timeout: a call that did not finish says
    nothing, and the callers read empty output as "nothing to report"."""
    done = check_stages.run_group(
        argv, cwd=root, stage=check_stages.Limit(stage, GIT_TIMEOUT), env=env, input=input
    )
    if done.returncode == check_stages.STAGE_TIMED_OUT:
        raise GitStopped(done.stderr.strip().splitlines()[-1])
    return done


def git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run_git(["git", *args], root, f"git {args[0]}")


@dataclass(frozen=True)
class GitState:
    sha: str | None
    dirty: bool


def git_state(root: Path) -> GitState:
    """The short HEAD sha (None before the first commit) and whether the tree has changes."""
    head = git(root, "rev-parse", "--short=7", "HEAD")
    sha = head.stdout.strip() if head.returncode == 0 else None
    return GitState(sha=sha or None, dirty=bool(git(root, "status", "--porcelain").stdout.strip()))


def listing(root: Path) -> list[Path]:
    """Files git lists below root (tracked, or untracked and not ignored), relative to it."""
    listing = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return [Path(name) for name in listing.stdout.split("\0") if name and (root / name).is_file()]


def nested_roots(files: list[Path]) -> list[Path]:
    """Directories below the root that hold their own `pyproject.toml`: projects of their own."""
    return sorted(
        {
            path.parent
            for path in files
            if path.name == PYPROJECT and path.parent != Path() and not skipped_dir(path)
        }
    )


def project_files(
    root: Path, suffixes: tuple[str, ...], listing: list[Path] | None = None
) -> list[Path]:
    """The project's tracked and untracked-but-not-ignored files with these suffixes.

    Left out: `.coven/`, and the directories of Python projects nested below (their own
    project checks them). Pass `listing` (from `listing()`) to avoid asking git again.
    """
    files = all_files(root, listing)
    nested = nested_roots(files)
    return [
        root / path
        for path in files
        if path.parts[0] != STANDARD_DIR
        and path.suffix in suffixes
        and not any(path.is_relative_to(directory) for directory in nested)
    ]


OUT_OF_SCOPE_ATTRIBUTES = ("linguist-vendored", "linguist-generated")
OUT_OF_SCOPE_VALUES = ("set", "true")
PYTHON_SUFFIXES = (".py", ".pyi", ".ipynb")


def local_attributes(root: Path) -> str | None:
    """The repo's `info/attributes` path when it holds anything; git cannot be told to skip it."""
    where = git(root, "rev-parse", "--git-path", "info/attributes").stdout.strip()
    try:
        content = (root / where).read_text(encoding="utf-8", errors="replace") if where else ""
    except OSError:
        return None
    return where if content.strip() else None


def excluded_files(root: Path, files: list[Path]) -> set[Path]:
    """The files the committed `.gitattributes` mark `linguist-vendored` or `linguist-generated`.

    Attributes are read from HEAD's tree, so uncommitted `.gitattributes` edits do not count;
    global and system attributes files are ignored, and local ones fail the settings stage.
    """
    if not files or local_attributes(root):  # the settings stage rejects local attributes
        return set()
    names = [file.relative_to(root).as_posix() for file in files]
    command = ["git", "-c", "core.attributesFile=/dev/null", "check-attr", "--source=HEAD"]
    done = _run_git(
        [*command, "-z", "--stdin", *OUT_OF_SCOPE_ATTRIBUTES],
        root,
        "git check-attr",
        env={**os.environ, "GIT_ATTR_NOSYSTEM": "1"},
        input="\0".join(names) + "\0",
    )
    fields = done.stdout.split("\0")
    marked = {
        fields[i] for i in range(0, len(fields) - 2, 3) if fields[i + 2] in OUT_OF_SCOPE_VALUES
    }
    return {file for file, name in zip(files, names, strict=True) if name in marked}


PYPROJECT = "pyproject.toml"
STANDARD_DIR = ".coven"
# What `coven project` installs into the root `.coven/`; tool caches also land there.
# `__pycache__` is not one of them: Python may load bytecode found there in place of the source.
STANDARD_FILES = (
    "check.py",
    "check_mod.py",
    "check_python.py",
    "check_repo.py",
    "check_stages.py",
    "check_ts.py",
    "eslint.config.mjs",
    "ruff.toml",
    "tsconfig.base.json",
)
TOOL_CACHES = frozenset((".ruff_cache", ".mypy_cache", ".pytest_cache"))
# Directories the config walk never enters: git's own, virtualenvs and packages; and, at the
# project root only, the standard's own `.coven/`.
UNWALKED_DIRS = frozenset((".git", ".venv", "venv", "node_modules"))


def shown(paths: list[str], limit: int = 5) -> str:
    more = f" and {len(paths) - limit} more" if len(paths) > limit else ""
    return ", ".join(paths[:limit]) + more


def under(rel: Path, directories: list[Path]) -> bool:
    return any(directory == Path() or rel.is_relative_to(directory) for directory in directories)


def all_files(root: Path, listed: list[Path] | None) -> list[Path]:
    return listing(root) if listed is None else listed


def _installed(below: Path, name: str) -> bool:
    """Whether `.coven/<below>/<name>` is a file the standard installs."""
    return below == Path() and name in STANDARD_FILES


SYMLINK_PROBLEM = "not allowed (a symlink; the standard installs plain files)"


def unowned_problems(root: Path) -> list[str]:
    """Files in the root `.coven/` the standard did not install: nothing checks them.

    Tool caches there may hold anything but Python source or notebooks. No symlink is allowed,
    and neither is a symlinked `.coven/`: the standard's files would be read from elsewhere.
    """
    top = root / STANDARD_DIR
    if top.is_symlink():
        return [f"{STANDARD_DIR}: {SYMLINK_PROBLEM}"]
    problems = {}
    for directory, subdirs, names in os.walk(top):
        here = Path(directory)
        below = here.relative_to(top)
        for name in (*subdirs, *names):
            rel = (here / name).relative_to(root).as_posix()
            if (here / name).is_symlink():
                problems[rel] = SYMLINK_PROBLEM
            elif name in names and (problem := _file_problem(below, name)):
                problems[rel] = problem
    return [f"{rel}: {problem}" for rel, problem in sorted(problems.items())]


def _file_problem(below: Path, name: str) -> str | None:
    """Why the file `.coven/<below>/<name>` may not be there; None when it may."""
    cached = any(part in TOOL_CACHES for part in below.parts)
    if Path(name).suffix in PYTHON_SUFFIXES if cached else not _installed(below, name):
        return f"not allowed (the standard installs only {', '.join(STANDARD_FILES)})"
    return None


def attributes_problems(root: Path) -> list[str]:
    where = local_attributes(root)
    if where is None:
        return []
    return [f"{where}: not allowed (local git attributes can hide code from the check)"]


def own_worktrees(repo: Path) -> set[Path]:
    """The repo's linked worktrees, as git records them: other checkouts with their own check."""
    listed = git(repo, "worktree", "list", "--porcelain").stdout.splitlines()
    paths = {
        Path(line.removeprefix("worktree ")).resolve()
        for line in listed
        if line.startswith("worktree ")
    }
    return paths - {repo.resolve()}


def walk_problems(repo: Path, files: list[Path]) -> list[str]:
    """A `.coven/` below the repo root, and a `pyproject.toml` git does not list.

    The standard's files live in one `.coven/` at the repo root; a hidden `pyproject.toml`
    is still read by ruff and pytest, but no project check looks at it. The repo's own linked
    worktrees (such as `.worktrees/<branch>`) are other checkouts and are not walked.
    """
    known = {repo / path.parent for path in files if path.name == PYPROJECT}
    worktrees = own_worktrees(repo)
    problems = []
    for directory, subdirs, names in os.walk(repo):
        here = Path(directory)
        if STANDARD_DIR in subdirs and here != repo:
            rel = (here / STANDARD_DIR).relative_to(repo).as_posix()
            problems.append(f"{rel}: not allowed ({STANDARD_DIR}/ lives only at the repo root)")
        subdirs[:] = [
            name
            for name in subdirs
            if name not in (*UNWALKED_DIRS, STANDARD_DIR)
            and (here / name).resolve() not in worktrees
        ]
        if PYPROJECT in names and here not in known:
            rel = (here / PYPROJECT).relative_to(repo).as_posix()
            problems.append(f"{rel}: hidden from git; ruff and pytest read it")
    return sorted(problems)


def node_modules_problems(repo: Path) -> list[str]:
    """Each `node_modules` directory holding files git tracks: tsc reads them, no check does.

    Untracked files there (installed dependencies) are left alone.
    """
    tracked = git(repo, "ls-files", "-z", "--cached").stdout.split("\0")
    directories = set()
    for name in tracked:
        parts = Path(name).parts[:-1]
        if NODE_MODULES in parts:
            directories.add(Path(*parts[: parts.index(NODE_MODULES) + 1]).as_posix())
    return [
        f"{directory}: not allowed to hold tracked files (nothing checks them)"
        for directory in sorted(directories)
    ]


def repo_problems(repo: Path, listing: list[Path] | None = None) -> list[str]:
    """The settings problems that belong to the repo, not to one project."""
    return (
        attributes_problems(repo)
        + unowned_problems(repo)
        + walk_problems(repo, all_files(repo, listing))
        + node_modules_problems(repo)
    )


def outside_problems(repo: Path, projects: list[Project], listing: list[Path]) -> list[str]:
    """Source files no project covers: nothing would check them.

    Python files must sit below a Python project; TypeScript and JavaScript files, and the
    framework components the standard does not check yet, below a TypeScript project or a Claude
    Code mod. Exempt: vendored and generated files (.gitattributes), the repo's
    `.coven/`, and TypeScript below `node_modules` (a Python file there is not exempt; tracked
    files there are a problem of their own, see `node_modules_problems`).
    """
    python = [p.root.relative_to(repo) for p in projects if p.kind == "python"]
    scanned = [p.root.relative_to(repo) for p in projects if p.kind in ("typescript", "mod")]
    outside = [
        path
        for path in listing
        if (
            path.suffix in PYTHON_SUFFIXES
            and path.parts[0] != STANDARD_DIR
            and not under(path, python)
        )
        or (
            path.suffix in SCANNED_TS_SUFFIXES
            and not skipped_dir(path)
            and not under(path, scanned)
        )
    ]
    exempt = excluded_files(repo, [repo / path for path in outside])
    return [
        f"{path.as_posix()}: outside every project" for path in outside if repo / path not in exempt
    ]


# Directories no project is searched for in: dependencies, and the standard's own files.
NODE_MODULES = "node_modules"
SKIPPED_DIRS = (NODE_MODULES, STANDARD_DIR)
TS_CONFIG = "tsconfig.json"
PACKAGE_JSON = "package.json"
PNPM_WORKSPACE = "pnpm-workspace.yaml"
# Package manager by lockfile, in the order they are tried; `bun.lockb` is bun's older format.
LOCKFILES = (
    ("package-lock.json", "npm"),
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("bun.lock", "bun"),
    ("bun.lockb", "bun"),
)


def skipped_dir(path: Path) -> bool:
    return any(part in SKIPPED_DIRS for part in path.parts[:-1])


@dataclass(frozen=True)
class Project:
    root: Path
    kind: Literal["python", "typescript", "mod"]
    # The package manager of a TypeScript project; None without a lockfile, and for a mod.
    manager: str | None


def _is_workspace(repo: Path, directory: Path, files: set[Path]) -> bool:
    """Whether the package.json declares `workspaces` (npm, yarn) or pnpm has a workspace file."""
    if directory / PNPM_WORKSPACE in files:
        return True
    try:
        data = json.loads((repo / directory / PACKAGE_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and isinstance(data.get("workspaces"), list | dict)


def _typescript_dirs(repo: Path, files: set[Path]) -> list[Path]:
    """The TypeScript projects' directories: a workspace root takes in everything below it."""
    packages = {path.parent for path in files if path.name == PACKAGE_JSON}
    configured = {path.parent for path in files if path.name == TS_CONFIG} & packages
    workspaces = {
        directory
        for directory in packages
        if _is_workspace(repo, directory, files)
        and any(inner.is_relative_to(directory) for inner in configured)
    }
    candidates = configured | workspaces
    return sorted(
        directory
        for directory in candidates
        if not any(directory != outer and directory.is_relative_to(outer) for outer in workspaces)
    )


def _manager(repo: Path, directory: Path) -> str | None:
    return next((name for lock, name in LOCKFILES if (repo / directory / lock).is_file()), None)


MOD_MANIFEST = Path(".claude-plugin") / "plugin.json"
MOD_HOOKS = Path("hooks") / "hooks.json"


def is_mod(repo: Path, directory: Path, files: set[Path]) -> bool:
    """Whether `directory` (below `repo`) is a Claude Code mod: a plugin whose hooks file lists
    code `modules`.

    It has a manifest and a `hooks/hooks.json` whose JSON object holds a non-empty list under
    `modules`; a hooks file of commands alone is a plugin, not a mod. A hooks file that cannot be
    read as JSON makes it no mod: its sources then stay outside every project, which says so.
    """
    if directory / MOD_MANIFEST not in files or directory / MOD_HOOKS not in files:
        return False
    try:
        data = json.loads((repo / directory / MOD_HOOKS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    modules = data.get("modules") if isinstance(data, dict) else None
    return isinstance(modules, list) and bool(modules)


def _mod_dirs(repo: Path, files: set[Path], typescript: list[Path]) -> list[Path]:
    """The mods' directories, leaving out those a TypeScript project holds (it has its own tools)."""
    candidates = {
        path.parent.parent
        for path in files
        if path.parts[-2:] == MOD_MANIFEST.parts and is_mod(repo, path.parent.parent, files)
    }
    return sorted(
        directory
        for directory in candidates
        if not any(directory.is_relative_to(outer) for outer in typescript)
    )


def discover(repo: Path) -> list[Project]:
    """The repo's projects, sorted by path (a Python one before a TypeScript one in a directory).

    A Python project is a directory with `pyproject.toml`. A TypeScript project is a directory with
    `package.json` and `tsconfig.json`, except that an npm/yarn/pnpm workspace root is one project
    that takes in every package below it. A Claude Code mod (see `is_mod`) is a project too, unless
    a TypeScript project holds it. `node_modules` and `.coven` are not searched.
    """
    files = {path for path in listing(repo) if not skipped_dir(path)}
    python = [
        Project(repo / path.parent, "python", None) for path in files if path.name == PYPROJECT
    ]
    typescript_dirs = _typescript_dirs(repo, files)
    typescript = [
        Project(repo / directory, "typescript", _manager(repo, directory))
        for directory in typescript_dirs
    ]
    mods = [Project(repo / path, "mod", None) for path in _mod_dirs(repo, files, typescript_dirs)]
    return sorted([*python, *typescript, *mods], key=lambda project: (project.root, project.kind))


def _resolves(root: Path, ref: str) -> bool:
    return git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode == 0


DEFAULT_BRANCHES = ("origin/HEAD", "origin/main", "origin/master", "main", "master")


def _rev(root: Path, *args: str) -> str | None:
    done = git(root, *args)
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def _merge_base(root: Path, ref: str) -> str | None:
    """The commit where HEAD's history meets `ref`'s, as a full sha."""
    if not _resolves(root, ref):
        return None
    return _rev(root, "merge-base", "HEAD", ref)


def _default_base(root: Path) -> str | None:
    """Where this branch left the default branch; HEAD~1 on the default branch or without one."""
    branch = next((ref for ref in DEFAULT_BRANCHES if _resolves(root, ref)), None)
    point = _merge_base(root, branch) if branch else None
    if point is not None and point != _rev(root, "rev-parse", "HEAD"):
        return point
    if branch is None:
        print("note: no default branch found; changed lines are measured from HEAD~1")
    return _rev(root, "rev-parse", "--verify", "--quiet", "HEAD~1^{commit}")


def short(root: Path, sha: str) -> str:
    return _rev(root, "rev-parse", "--short=7", sha) or sha[:7]


def resolve_base(root: Path, requested: str | None) -> str | None:
    """The commit to diff against: where HEAD meets the requested ref, else the default.

    A requested ref that does not resolve, or whose merge-base is HEAD itself (an empty diff,
    e.g. the default branch), gets the default path's fallback.
    """
    if requested is None:
        return _default_base(root)
    point = _merge_base(root, requested)
    if point is not None and point != _rev(root, "rev-parse", "HEAD"):
        return point
    fallback = _default_base(root)
    if fallback is not None:
        why = "not found" if point is None else "is HEAD itself"
        print(f"note: base {requested} {why}, using {short(root, fallback)}")
    return fallback


# An agent's name, or an address on one of its vendors' domains (whole domains, subdomains too).
_AGENT_NAME = r"\b(?:claude|codex|opencode|copilot)\b"
_AGENT_DOMAIN = r"(?:[\w-]+\.)*(?:anthropic\.com|openai\.com|opencode\.ai)(?=[>\s]|$)"
# A trailer names the agent before its `<address>`; a bullet that merely quotes one does not match.
ATTRIBUTION_LINE = re.compile(
    rf"^\s*co-authored-by:(?:[^<]*{_AGENT_NAME}|.*@{_AGENT_DOMAIN})"
    rf"|^\W*generated with\s+\[?{_AGENT_NAME}",
    re.IGNORECASE,
)
_LOG_FIELD = "\x1f"


def attribution_problems(root: Path, base: str | None) -> list[str]:
    """One problem per commit in `base..HEAD` whose message names an agent as author or tool.

    A `Co-authored-by:` trailer for an agent and a "Generated with <agent>" line are the lines
    agents add by default; a human co-author passes. Without a base there is nothing to compare.
    """
    if base is None:
        return []
    log = git(root, "log", "--reverse", "-z", f"--format=%h{_LOG_FIELD}%B", f"{base}..HEAD")
    if log.returncode != 0:
        reason = next(iter(log.stderr.strip().splitlines()), "git log failed")
        return [f"cannot read commit messages in {base}..HEAD: {reason}"]
    problems = []
    for entry in filter(None, log.stdout.split("\0")):
        sha, _, message = entry.partition(_LOG_FIELD)
        offending = next(
            (text for text in message.splitlines() if ATTRIBUTION_LINE.match(text)), None
        )
        if offending is not None:
            problems.append(f'commit {sha.strip()}: agent attribution line "{offending.strip()}"')
    return problems


def where(repo: Path, project: Project) -> str:
    """The project's directory below the repo root, `.` for the root itself."""
    return project.root.relative_to(repo).as_posix()


def prefixed(where: str, message: str) -> str:
    return message if where == "." else f"{where}: {message}"


TS_SUFFIXES = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
# Components of frameworks tsc and the base ESLint config do not read: scanned for suppressions,
# and a settings problem until the standard checks them.
FRAMEWORK_SUFFIXES = (".vue", ".svelte", ".astro")
SCANNED_TS_SUFFIXES = (*TS_SUFFIXES, *FRAMEWORK_SUFFIXES)
FRAMEWORK_PROBLEM = (
    "not checked by the standard yet (tsc and the base ESLint config do not cover it)"
)


@dataclass(frozen=True)
class TsFiles:
    """The files git lists in a TypeScript project or mod, minus nested TypeScript projects and
    mods, `node_modules` and `.coven/`."""

    root: Path
    listed: list[Path]  # every such file (absolute)
    skipped: set[Path]  # the vendored and generated ones among them (.gitattributes)
    nested: list[Path]  # the TypeScript projects and mods inside, checked on their own

    @classmethod
    def of(cls, project: Project, projects: list[Project]) -> TsFiles:
        root = project.root
        nested = [
            p.root
            for p in projects
            if p.kind in ("typescript", "mod") and p.root != root and p.root.is_relative_to(root)
        ]
        listed = [
            root / path
            for path in listing(root)
            if not skipped_dir(path) and not any((root / path).is_relative_to(n) for n in nested)
        ]
        return cls(root, listed, excluded_files(root, listed), nested)

    def scanned(self) -> list[Path]:
        return [path for path in self.listed if path.suffix in SCANNED_TS_SUFFIXES]

    def skipped_count(self) -> int:
        """How many of the scanned files are vendored or generated."""
        return len([path for path in self.scanned() if path in self.skipped])

    def kept(self) -> list[Path]:
        """Below the root: the files the stages read."""
        return [path.relative_to(self.root) for path in self.listed if path not in self.skipped]

    def ignored(self, repo: Path) -> list[Path]:
        """Below the root: what ESLint leaves out (nested projects, skipped files, `.coven/`)."""
        skipped = [path for path in self.skipped if path.suffix in TS_SUFFIXES]
        paths = {path.relative_to(self.root) for path in (*self.nested, *skipped)}
        if self.root == repo:
            paths.add(Path(STANDARD_DIR))
        return sorted(paths)


def framework_problems(files: TsFiles) -> list[str]:
    """A settings problem for each framework component in the project (skipped ones aside)."""
    return [
        f"{path.relative_to(files.root).as_posix()}: {FRAMEWORK_PROBLEM}"
        for path in files.scanned()
        if path.suffix in FRAMEWORK_SUFFIXES and path not in files.skipped
    ]
