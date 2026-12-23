"""What evals/run.py and the pilot harness share: throwaway repos, homes and plugin copies, the
login token and its mask, and the signals that must not skip the clean-up."""

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import FrameType
from typing import NoReturn

from coven import paths
from coven.proc import PARENT_SIGNALS, run_reaped

LOGIN_VARIABLE = "CLAUDE_CODE_OAUTH_TOKEN"
MASKED = "[token]"
GIT_TIMEOUT = 30.0
REASON_LIMIT = 200
EMPTY_STORE = ("user", "systems", "projects")
# What `coven memory init` writes, and `is_store` asks for. Not imported: --coven can name another
# coven than the one that runs this file, and the session's store is made for that one.
STORE_ATTRIBUTES = (".gitattributes", "INDEX.md merge=union\n")
GIT_OPTIONS = (
    "-c",
    "init.defaultBranch=main",
    "-c",
    "user.name=Sam Rivera",
    "-c",
    "user.email=sam.rivera@example.invalid",
    "-c",
    "commit.gpgsign=false",
)
# Left out of coven's copy: a role that lists the plugin folder would find its own cases and the
# cases' good and bad wordings there, and in the specs, the plans and the decision suite's document
# their pass criteria, and in the research reports what the pilot's tasks are like. The rest of
# tests/ stays: an installed coven has it too.
NOT_COPIED = (
    "evals/",
    "bench/",
    "tests/evals/",
    "docs/specs/",
    "docs/plans/",
    "docs/research/",
    "docs/decision-memory-evals.md",
)
GROUP_AND_OTHERS = 0o077
VERSION = re.compile(r"\d+(\.\d+)*")


class SetupError(Exception):
    """A run cannot be set up: the message says what is wrong, for stderr."""


class UsageError(Exception):
    """What the user typed cannot be used; the message is one line for stderr."""


def search_path() -> str:
    return os.environ.get("PATH", os.defpath)


def mask(text: str, token: str) -> str:
    """`text` without the token, also as JSON would write it; as it is when there is no token."""
    if not token:
        return text
    escaped = json.dumps(token, ensure_ascii=False)[1:-1]
    return text.replace(token, MASKED).replace(escaped, MASKED)


def first_line(text: str, token: str) -> str:
    """The first line of `text`, masked and no longer than a reason may be."""
    lines = mask(text, token).strip().splitlines()
    return lines[0].strip()[:REASON_LIMIT] if lines else ""


# Repos and plugin copies


def git(folder: Path, *args: str) -> str:
    """Runs git in `folder` under an invented identity, without signing and without the user's
    git configuration, and gives its output."""
    environment = {
        "PATH": search_path(),
        "HOME": str(folder),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    try:
        done = run_reaped(
            ["git", *GIT_OPTIONS, *args], timeout=GIT_TIMEOUT, cwd=folder, env=environment
        )
    except subprocess.TimeoutExpired as error:
        raise SetupError(f"git {args[0]} in {folder} took more than {GIT_TIMEOUT:g} s") from error
    if done.returncode != 0:
        raise SetupError(f"git {args[0]} in {folder} failed: {first_line(done.stderr, '')}")
    return done.stdout


def make_repo(
    folder: Path,
    source: Path | None,
    empty_folders: Sequence[str],
    *,
    default_file: tuple[str, str] | None = None,
) -> None:
    """A git repo at `folder` with one commit: the files of `source`, or `empty_folders`, and the
    `(name, text)` of `default_file` unless `source` has a file of that name."""
    if source is None:
        folder.mkdir(parents=True)
        for name in empty_folders:
            (folder / name).mkdir()
    else:
        shutil.copytree(source, folder, symlinks=True)
    if default_file is not None and not os.path.lexists(folder / default_file[0]):
        (folder / default_file[0]).write_text(default_file[1], encoding="utf-8")
    git(folder, "init", "-q")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "--allow-empty", "-m", "Initial commit")


def _tracked_files(repo: Path) -> list[str]:
    try:
        listing = git(repo, "ls-files", "-z")
    except SetupError as error:
        raise SetupError(f"--coven must be a git repository: {error}") from error
    return [name for name in listing.split("\0") if name]


def _drop_dependencies(manifest: Path) -> None:
    """Claude Code loads coven from a directory only when its manifest names no dependency."""
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SetupError(f"{manifest} cannot be read as JSON: {error}") from error
    if not isinstance(data, dict):
        raise SetupError(f"{manifest} must hold a JSON object")
    data.pop("dependencies", None)
    manifest.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def copy_coven(source: Path, target: Path) -> None:
    """The files git tracks in `source` except `NOT_COPIED`, as they are now, and no dependencies."""
    for name in _tracked_files(source):
        origin = source / name
        if name.startswith(NOT_COPIED):
            continue
        if not os.path.lexists(origin):  # tracked, and deleted in the working tree
            continue
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(origin, target / name, follow_symlinks=False)
    _drop_dependencies(target / ".claude-plugin" / "plugin.json")


def write_config(home: Path, store: Path) -> None:
    folder = home / ".config" / "coven"
    folder.mkdir(parents=True)
    (folder / "config.json").write_text(json.dumps({"memory_path": str(store)}), encoding="utf-8")


def _version(name: str) -> tuple[int, ...] | None:
    if VERSION.fullmatch(name) is None:
        return None
    return tuple(int(part) for part in name.split("."))


def newest_superpowers() -> Path | None:
    """The installed superpowers folder with the highest version number (7.10.0 is above 7.9.0)."""
    base = paths.claude_dir() / "plugins" / "cache" / "claude-plugins-official" / "superpowers"
    if not base.is_dir():
        return None
    numbered = [(_version(folder.name), folder) for folder in base.iterdir() if folder.is_dir()]
    versions = [(version, folder) for version, folder in numbered if version is not None]
    return max(versions, key=lambda pair: pair[0])[1] if versions else None


# The token


def _token_text(file: Path | None) -> str:
    if file is None:
        return os.environ.get(LOGIN_VARIABLE, "")
    try:
        mode = file.stat().st_mode
        if mode & GROUP_AND_OTHERS:
            raise UsageError(f"{file} can be read by others: run chmod 600 on it")
        return file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise UsageError(f"{file} cannot be read as text ({type(error).__name__})") from error


def read_token(file: Path | None) -> str:
    """The login token from `file`, which only its owner may read, else from the environment."""
    token = _token_text(file).strip()
    if not token:
        raise UsageError(f"no token: set {LOGIN_VARIABLE}, or name a file with --token-file")
    return token


# Signals


@contextlib.contextmanager
def exit_on_signal() -> Iterator[None]:
    """While inside, TERM and HUP end this process with 128 plus the signal number.

    They end it through the `finally` clauses, so the temporary roots are deleted. A running
    session is ended first by `signals_end_group`, which calls this handler after killing it.
    """

    def leave(signum: int, _frame: FrameType | None) -> NoReturn:
        raise SystemExit(128 + signum)

    previous = {signum: signal.signal(signum, leave) for signum in PARENT_SIGNALS}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)
