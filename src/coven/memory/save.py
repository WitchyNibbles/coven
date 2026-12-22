"""`coven memory save`: write or delete one entry of the memory store and commit it.

A sandboxed Codex session runs this command outside its sandbox and without a prompt, with
arguments from a model that may have read hostile text. So it takes one entry name and nothing
that moves it elsewhere, the commit holds that entry and the INDEX.md files the store's pre-commit
hook rebuilds, and a commit that is refused leaves the store and its index as they were.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import shlex
import stat
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

from coven.errors import CovenError
from coven.memory import entries, folders, store

ROLE_VAR: Final = "COVEN_SESSION_ROLE"
LOCK_NAME: Final = "coven-save.lock"
SOURCE_LIMIT: Final = 64 * 1024  # bytes
NEW_ENTRY_MODE: Final = 0o644
# git reads these in a path as a pattern that matches other files; a backslash escapes in one.
PATTERN_CHARACTERS: Final = frozenset("*?[\\")
NOT_ENTRY_NAMES: Final = frozenset(name.casefold() for name in entries.NOT_ENTRIES)
NOT_KEYS: Final = frozenset({"", ".", "..", ".git"})
IN_PROGRESS: Final = ("MERGE_HEAD", "rebase-merge", "rebase-apply")


def _is_name(name: str) -> bool:
    return (
        name.endswith(folders.ENTRY_SUFFIX)
        and not name.startswith(".")
        and name.casefold() not in NOT_ENTRY_NAMES
    )


def _entry_parts(entry: str) -> list[str]:
    """The parts of `entry`, judged as text: `user/<name>.md`, `systems/<name>.md` or
    `projects/<key>/<name>.md`."""
    parts = entry.split("/")
    match parts:
        case [folder, name] if folder in folders.FLAT_FOLDERS:
            shaped = _is_name(name)
        case [folders.PROJECTS, key, name]:
            shaped = key.casefold() not in NOT_KEYS and _is_name(name)
        case _:
            shaped = False
    if not shaped or not entry.isprintable() or PATTERN_CHARACTERS.intersection(entry):
        raise CovenError(
            f"{entry!r} is not an entry: give user/<name>.md, systems/<name>.md or "
            "projects/<key>/<name>.md"
        )
    return parts


def _open_without_blocking(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NONBLOCK | os.O_NOCTTY)


def _read_source(source: Path) -> bytes:
    """The bytes of `source`, checked to be the text of an entry. No error shows any of it."""
    try:
        with open(source, "rb", opener=_open_without_blocking) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise CovenError(f"{source} is not a file")
            data = file.read(SOURCE_LIMIT + 1)
    except OSError as error:
        raise folders.unreadable(source, error) from error
    if len(data) > SOURCE_LIMIT:
        raise CovenError(f"{source} is larger than {SOURCE_LIMIT} bytes")
    try:
        entry = entries.read_entry(source.name, data.decode("utf-8"))
    except UnicodeDecodeError:
        raise CovenError(f"{source} is not UTF-8 text") from None
    if not entry.name or not entry.description:
        raise CovenError(f"{source} needs frontmatter with a name and a description")
    return data


def _mode(path: Path) -> int | None:
    """The mode of what is at `path`, a link not followed; None when nothing is there."""
    try:
        return os.lstat(path).st_mode
    except FileNotFoundError:
        return None
    except OSError as error:
        raise folders.unreadable(path, error) from error


def _check_on_disk(root: Path, parts: Sequence[str]) -> None:
    """Refuse an entry reached through a link, or anything but folders down to a plain file."""
    for depth in range(1, len(parts) + 1):
        path = root.joinpath(*parts[:depth])
        mode = _mode(path)
        is_wanted = stat.S_ISREG if depth == len(parts) else stat.S_ISDIR
        if mode is not None and not is_wanted(mode):
            raise CovenError(f"{path} is a link or not what an entry's path holds; nothing changed")


def _replace(path: Path, data: bytes, mode: int) -> None:
    """Put a new file with `data` at `path` in one step; never writes through a link."""
    handle, temp = tempfile.mkstemp(prefix=".coven-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(temp, mode)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def _kept(path: Path) -> tuple[bytes, int] | None:
    """What `_put_back` needs to restore `path`: its bytes and mode, or None when it is not there."""
    mode = _mode(path)
    return None if mode is None else (path.read_bytes(), stat.S_IMODE(mode))


def _put_back(path: Path, kept: tuple[bytes, int] | None) -> None:
    if _kept(path) == kept:
        return
    if kept is None:
        path.unlink()
    else:
        _replace(path, *kept)


def _index_files(root: Path, entry: Path) -> list[Path]:
    """Every INDEX.md the store's hook may write or remove; a linked one it leaves alone."""
    found = [root / name for name in folders.FLAT_FOLDERS]
    found += [path for path in (root / folders.PROJECTS).glob("*") if folders.real_folder(path)]
    indexes = [folder / entries.INDEX for folder in {*found, entry.parent}]
    return [index for index in indexes if not index.is_symlink()]


@contextlib.contextmanager
def _restored_on_failure(paths: Sequence[Path]) -> Iterator[None]:
    """Put each of `paths` back as it was, without the folders made for it, when the block fails."""
    kept = {path: _kept(path) for path in paths}
    new_folders = [folder for path in paths for folder in path.parents if not folder.exists()]
    try:
        yield
    except BaseException:
        for path, before in kept.items():
            _put_back(path, before)
        for folder in new_folders:  # the deepest of a path first
            with contextlib.suppress(FileNotFoundError):
                folder.rmdir()
        raise


@contextlib.contextmanager
def _one_save_at_a_time(git_dir: Path) -> Iterator[None]:
    with (git_dir / LOCK_NAME).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise CovenError("another coven memory save is running; run this one again") from error
        yield


def _check_store_is_ready(path: Path, git_dir: Path, entry: str) -> None:
    """Refuse a store in which the commit would not be this one entry, scanned by the hook."""
    lock = git_dir / "index.lock"
    if lock.exists():
        raise CovenError(
            f"git holds {lock}; wait for the other git process, or remove it when none is running"
        )
    if any((git_dir / name).exists() for name in IN_PROGRESS):
        raise CovenError(f"{path} is in the middle of a merge or rebase; finish or abort it first")
    if problem := store.hook_problem(path):
        raise CovenError(
            f"the pre-commit hook of {path} is not current ({problem}), so the entry would not be "
            f"scanned for secrets; run coven memory init --path {shlex.quote(str(path))}"
        )
    staged = store.git(path, "diff", "--cached", "--name-only", "--no-renames", "-z").stdout
    if others := [name for name in staged.split("\0") if name and name != entry]:
        raise CovenError(
            f"{path} has other staged changes ({', '.join(others[:5])}); commit or unstage them first"
        )


def _write(target: Path, data: bytes | None) -> None:
    if data is None:
        target.unlink()
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = _mode(target)
    _replace(target, data, NEW_ENTRY_MODE if mode is None else stat.S_IMODE(mode))


def _commit_staged(path: Path, entry: str, message: str) -> None:
    if store.git(path, "diff", "--cached", "--quiet", check=False).returncode == 0:
        raise CovenError(f"nothing to commit: {entry} is already committed with that text")
    store.commit(path, message)


def _write_and_commit(
    path: Path, entry: str, data: bytes | None, message: str, git_index: Path
) -> None:
    target = path / entry
    if data is None and _mode(target) is None:
        raise CovenError(f"there is no {entry} to delete")
    with _restored_on_failure([target, *_index_files(path, target)]):
        _write(target, data)
        index_before = _kept(git_index)
        store.git(path, "add", "--", entry)
        # Only from here: an `add` that failed wrote nothing, and another git may hold the index.
        try:
            _commit_staged(path, entry, message)
        except BaseException:
            _put_back(git_index, index_before)
            raise


def save(
    store_path: Path, entry: str, source: Path | None, message: str, environ: Mapping[str, str]
) -> None:
    """Write the text of `source` as `entry` of the store, or delete `entry` when `source` is
    None, and commit it with the indexes.

    `CovenError` when the session has a role, `entry` is not an entry, `source` is not the text of
    one, or the store or its hook refuses; the store is then as it was.
    """
    if ROLE_VAR in environ:
        raise CovenError(
            f"save writes the memory store; this session has {ROLE_VAR} set, so send the fact to "
            "the general manager"
        )
    parts = _entry_parts(entry)
    data = None if source is None else _read_source(source)
    if not store.is_store(store_path):
        raise CovenError(
            f"{store_path} is not a coven memory store; run coven memory init --path "
            f"{shlex.quote(str(store_path))}"
        )
    git_dir = Path(store.git(store_path, "rev-parse", "--absolute-git-dir").stdout.rstrip("\n"))
    try:
        with _one_save_at_a_time(git_dir):
            _check_store_is_ready(store_path, git_dir, entry)
            _check_on_disk(store_path, parts)
            _write_and_commit(store_path, entry, data, message, git_dir / "index")
    except OSError as error:
        raise CovenError(f"cannot save {entry}: {error}") from error
