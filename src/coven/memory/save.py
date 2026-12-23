"""`coven memory save`: write or delete one entry of the memory store and commit it.

A sandboxed Codex session runs this command outside its sandbox and without a prompt, with
arguments from a model that may have read hostile text. So it takes one entry name and nothing
that moves it elsewhere, and no entry that decides production approvals. The commit holds that
entry and the INDEX.md files the store's pre-commit hook rebuilds. Nothing uncommitted is written
over, and a commit that is refused leaves the store as it was. What another process changed or
staged meanwhile stays as that process left it.
"""

from __future__ import annotations

import contextlib
import fcntl
import functools
import os
import shlex
import stat
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final, NamedTuple

from coven.config import ROLE_VAR
from coven.errors import CovenError
from coven.memory import adopt, entries, folders, store
from coven.memory.hook_loader import load_hook

LOCK_NAME: Final = "coven-save.lock"
SOURCE_LIMIT: Final = 64 * 1024  # bytes
NEW_ENTRY_MODE: Final = 0o644
# git reads these in a path as a pattern that matches other files; a backslash escapes in one.
PATTERN_CHARACTERS: Final = frozenset("*?[\\")
NOT_ENTRY_NAMES: Final = frozenset(name.casefold() for name in entries.NOT_ENTRIES)
NOT_KEYS: Final = frozenset({"", ".", "..", ".git"})
# `user/` entries: `prod-<kind>.md` holds the answers the manager gives for production steps, and
# `coven-autonomy-policy.md` what it approves by itself.
APPROVAL_PREFIXES: Final = ("prod-", "coven-autonomy")
IN_PROGRESS: Final = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-merge",
    "rebase-apply",
)


class _Change(NamedTuple):
    """What one save makes of the store at `root`: `entry` holds `data`, or is deleted (None)."""

    root: Path
    entry: str
    data: bytes | None


def _is_name(name: str) -> bool:
    return (
        name.endswith(folders.ENTRY_SUFFIX)
        and not name.startswith(".")
        and name.casefold() not in NOT_ENTRY_NAMES
    )


def _decides_approvals(parts: Sequence[str]) -> bool:
    """Whether the general manager decides production approvals from the entry, in any case."""
    name = parts[-1].casefold()
    match parts:
        case ["systems", _]:
            return True
        case ["user", _]:
            return name.startswith(APPROVAL_PREFIXES)
        case _:
            return name.endswith(adopt.STATE_SUFFIX)


def _entry_parts(entry: str) -> list[str]:
    """The parts of `entry`, judged as text: `user/<name>.md` or `projects/<key>/<name>.md`, and
    none that decides production approvals."""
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
            f"{entry!r} is not an entry: give user/<name>.md or projects/<key>/<name>.md"
        )
    if _decides_approvals(parts):
        raise CovenError(
            f"{entry!r} is not an entry save writes: the general manager writes systems/ entries, "
            "user/prod-*.md, user/coven-autonomy*.md and projects/<key>/*-state.md, which decide "
            "production approvals"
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
    if kept is None:
        path.unlink(missing_ok=True)
    else:
        _replace(path, *kept)


def _contents(path: Path) -> bytes | None:
    kept = _kept(path)
    return None if kept is None else kept[0]


def _index_files(root: Path, entry: Path) -> list[Path]:
    """Every INDEX.md the store's hook may write or remove; a linked one it leaves alone."""
    found = [root / name for name in folders.FLAT_FOLDERS]
    found += [path for path in (root / folders.PROJECTS).glob("*") if folders.real_folder(path)]
    indexes = [folder / entries.INDEX for folder in {*found, entry.parent}]
    return [index for index in indexes if not index.is_symlink()]


@contextlib.contextmanager
def _undone_on_failure(undo: Callable[[], None], unfinished: str) -> Iterator[None]:
    """Run `undo` when the block fails. When `undo` fails as well, the block's error still comes
    first, and `unfinished` says next to it what stays behind."""
    try:
        yield
    except BaseException as error:
        try:
            undo()
        except (CovenError, OSError) as failed:
            raise CovenError(f"{error}\n{unfinished}: {failed}") from error
        raise


@contextlib.contextmanager
def _restored_on_failure(
    change: _Change, before: Mapping[str, str]
) -> Iterator[list[Mapping[str, str]]]:
    """Put the entry and each INDEX.md back, without the folders made for them, when the block
    fails. A file that no longer holds what this save or the hook wrote there is left alone.
    `before` is what git's index held. The block adds what it holds once the entry is staged."""
    staged: list[Mapping[str, str]] = []
    root, entry, data = change
    target = root / entry
    kept = {path: _kept(path) for path in [target, *_index_files(root, target)]}
    new_folders = [folder for path in kept for folder in path.parents if not folder.exists()]

    def restore_file(path: Path, old: tuple[bytes, int] | None) -> None:
        now = _kept(path)
        if now == old:
            return
        name = path.relative_to(root).as_posix()
        if name == entry:
            written = frozenset({data})
        else:
            written = _written_by_commit(change, name, staged, had_index=name in before)
        if (None if now is None else now[0]) in written:
            _put_back(path, old)

    def restore() -> None:
        failed: list[str] = []
        for path, old in kept.items():
            try:
                restore_file(path, old)
            except (CovenError, OSError) as error:  # the other files are still to be put back
                failed.append(f"{path.relative_to(root).as_posix()}: {error}")
        for folder in new_folders:  # the deepest of a path first
            with contextlib.suppress(OSError):  # gone, or another process put a file in it
                folder.rmdir()
        if failed:
            raise CovenError("; ".join(failed))

    with _undone_on_failure(restore, "and could not put the files back"):
        yield staged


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
        raise CovenError(
            f"{path} is in the middle of a merge, rebase, cherry-pick or revert; "
            "finish or abort it first"
        )
    if problem := store.hook_problem(path):
        raise CovenError(
            f"the pre-commit hook of {path} is not current ({problem}), so the entry would not be "
            f"scanned for secrets; run coven memory init --path {shlex.quote(str(path))}"
        )
    staged = store.git(path, "diff", "--cached", "--name-only", "--no-renames", "-z").stdout
    others = [
        name for name in staged.split("\0") if name and name != entry and not _is_scope_index(name)
    ]
    if others:
        raise CovenError(
            f"{path} has other staged changes ({', '.join(others[:5])}); commit or unstage them first"
        )


def _is_scope_index(name: str) -> bool:
    """Whether `name` is an INDEX.md the store's hook builds."""
    match name.split("/"):
        case [folder, entries.INDEX]:
            return folder in folders.FLAT_FOLDERS
        case [folders.PROJECTS, _, entries.INDEX]:
            return True
        case _:
            return False


def _git_index(path: Path) -> dict[str, str]:
    """`<mode>,<object>` of every file in git's index."""
    found: dict[str, str] = {}
    for item in store.git(path, "ls-files", "--stage", "-z").stdout.split("\0"):
        if item:
            info, _, name = item.partition("\t")
            mode, blob, _stage_number = info.split(" ")
            found[name] = f"{mode},{blob}"
    return found


def _rebuilt_index(change: _Change, folder: str, tracked: Mapping[str, str]) -> str | None:
    """What the store's hook makes of the INDEX.md of `folder`, with its `tracked` files as
    `_git_index` gives them, once the change is made; None when it removes it. The `origin:` line is HEAD's: one that is not
    committed is the manager's."""
    path, entry, data = change
    listed = {
        name
        for name in tracked
        if name.endswith(folders.ENTRY_SUFFIX)
        and name.rpartition("/")[2] not in entries.NOT_ENTRIES
    }
    texts = {
        name: store.git(path, "cat-file", "blob", tracked[name].partition(",")[2]).stdout
        for name in listed - {entry}
    }
    if data is not None and entry.rpartition("/")[0] == folder:
        texts[entry] = data.decode("utf-8")
    found = [entries.read_entry(name.rpartition("/")[2], text) for name, text in texts.items()]
    head = store.git(path, "cat-file", "blob", f"HEAD:{folder}/{entries.INDEX}", check=False)
    origin = entries.origin_line(head.stdout) if head.returncode == 0 else None
    return entries.index_text(found, origin) if found or origin is not None else None


def _written_by_hook(
    change: _Change, index: str, files: Mapping[str, str], *, had_index: bool = False
) -> frozenset[bytes | None]:
    """What the store's hook writes to the INDEX.md `index` once the change is made and git's
    index holds `files`: one item, None when it removes the file; empty when it does not touch it.
    `had_index` says that git had the file before the commit, when the hook may have removed it
    since."""
    path, entry, _ = change
    mode = _mode(path / index)
    if mode is not None and stat.S_ISLNK(mode):
        return frozenset()  # the hook never writes through a link
    folder = index.rpartition("/")[0]
    tracked = {name: info for name, info in files.items() if name.rpartition("/")[0] == folder}
    if not had_index and not tracked and entry.rpartition("/")[0] != folder:
        return frozenset()  # the hook builds no index for a folder git has no file of
    rebuilt = _rebuilt_index(change, folder, tracked)
    return frozenset({None if rebuilt is None else rebuilt.encode("utf-8")})


def _written_by_commit(
    change: _Change, index: str, staged: Sequence[Mapping[str, str]], *, had_index: bool
) -> frozenset[bytes | None]:
    """What the hook of this save's commit may have written to the INDEX.md `index`. Another
    process may stage a file of its folder before the hook reads git's index or after it, so
    this takes that index as it was once the entry was staged (`staged`, empty before that) and
    as it is now."""
    written = (
        _written_by_hook(change, index, files, had_index=had_index)
        for files in (*staged, _git_index(change.root))
    )
    return frozenset().union(*written)


def _staged_contents(path: Path, name: str) -> bytes | None:
    """What git's index holds as `name`; None when it has no such file."""
    shown = store.git(path, "cat-file", "blob", f":{name}", check=False)
    return shown.stdout.encode("utf-8") if shown.returncode == 0 else None


def _hook_loses_nothing(change: _Change, index: str) -> bool:
    """Whether the commit keeps what the uncommitted INDEX.md `index` holds: the hook leaves the
    file alone, or the file already holds what the hook writes."""
    path = change.root
    written = _written_by_hook(change, index, _git_index(path))
    if not written:
        return True
    (rebuilt,) = written
    if rebuilt is not None and _staged_contents(path, index) == rebuilt:
        return True
    return _contents(path / index) == rebuilt


def _check_nothing_is_lost(path: Path, entry: str, data: bytes | None) -> None:
    """Refuse to write over uncommitted work. What a killed save left holds the bytes this one
    writes, so it can be run again."""
    status = store.git(
        path, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames"
    ).stdout
    for item in status.split("\0"):
        codes, name = item[:2], item[3:]
        if name == entry:
            # A staged version that the file no longer holds would be replaced too.
            staged_apart = codes[0] not in " ?" and codes[1] != " "
            safe = _contents(path / entry) == data and not staged_apart
        elif _is_scope_index(name):
            safe = _hook_loses_nothing(_Change(path, entry, data), name)
        else:
            continue
        if not safe:
            raise CovenError(
                f"{path / name} has uncommitted changes that saving would lose; "
                "commit or remove them first"
            )


def _staged_by_save(path: Path, entry: str) -> dict[str, str]:
    """What git's index holds of `entry` and of each INDEX.md: all a save can stage."""
    files = _git_index(path)
    return {name: info for name, info in files.items() if name == entry or _is_scope_index(name)}


def _staged_by_this_save(
    change: _Change, before: Mapping[str, str], staged: Mapping[str, str]
) -> list[str]:
    """What git's index no longer holds as it did `before` because of this save: what the save
    staged (`staged`, all of git's index once the entry was) or what its commit's hook did. What
    another process staged meanwhile is not named."""
    path, entry, _ = change
    now = _staged_by_save(path, entry)
    found: list[str] = []
    for name in sorted(before.keys() | now.keys()):
        if before.get(name) == now.get(name):
            continue
        if name == entry:
            ours = now.get(name) == staged.get(name)
        else:
            written = _written_by_commit(change, name, [staged], had_index=name in before)
            ours = _staged_contents(path, name) in written
        if ours:
            found.append(name)
    return found


def _unstage(change: _Change, before: Mapping[str, str], staged: Mapping[str, str]) -> None:
    """Give git's index back what it held `before`, where this save changed it."""
    ours = _staged_by_this_save(change, before, staged)
    try:
        for name in ours:
            if name in before:
                cached = f"{before[name]},{name}"
                store.git(change.root, "update-index", "--add", "--cacheinfo", cached)
            else:
                store.git(change.root, "update-index", "--force-remove", "--", name)
    except CovenError as error:
        command = shlex.join(["git", "-C", str(change.root), "reset", "-q", "--", *ours])
        raise CovenError(f"{error}\nto unstage them, run: {command}") from error


def _write(target: Path, data: bytes | None) -> None:
    if data is None:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = _mode(target)
    _replace(target, data, NEW_ENTRY_MODE if mode is None else stat.S_IMODE(mode))


def _stage(path: Path, entry: str, data: bytes | None) -> None:
    if data is None:  # `add` fails on a path that neither the folder nor the index has
        store.git(path, "rm", "--cached", "--quiet", "--ignore-unmatch", "--", entry)
    else:
        store.git(path, "add", "--", entry)


def _commit_staged(path: Path, entry: str, message: str) -> None:
    if store.git(path, "diff", "--cached", "--quiet", check=False).returncode == 0:
        raise CovenError(f"nothing to commit: git sees no change to {entry}")
    store.commit(path, message)


def _write_and_commit(path: Path, entry: str, data: bytes | None, message: str) -> None:
    target = path / entry
    in_head = store.git(path, "cat-file", "-e", f"HEAD:{entry}", check=False).returncode == 0
    if data is None and _mode(target) is None and not in_head:
        raise CovenError(f"there is no {entry} to delete")
    before = _staged_by_save(path, entry)
    change = _Change(path, entry, data)
    with _restored_on_failure(change, before) as staged_for_commit:
        _write(target, data)
        _stage(path, entry, data)
        staged = _git_index(path)
        staged_for_commit.append(staged)
        unstage = functools.partial(_unstage, change, before, staged)
        with _undone_on_failure(unstage, "and the save is still staged, as unstaging it failed"):
            _commit_staged(path, entry, message)


def _check_message(message: str) -> None:
    """Refuse a message with a token in it, by the patterns of the store's hook: `sync` would push
    it, and the hook sees only the files."""
    found: list[tuple[int, str]] = load_hook(store.HOOK_SOURCE).scan(message)
    if found:
        raise CovenError(f"the commit message looks like a {found[0][1]}; nothing was saved")


def save(
    store_path: Path, entry: str, source: Path | None, message: str, environ: Mapping[str, str]
) -> None:
    """Write the text of `source` as `entry` of the store, or delete `entry` when `source` is
    None, and commit it with the indexes.

    `CovenError` when the session has a role, `entry` is not an entry it writes, `source` is not
    the text of one, the message holds a token, uncommitted work would be lost, or the store or its
    hook refuses; the store is then as it was, but for what another process changed meanwhile.
    A clean-up that fails too is said after the reason.
    """
    if ROLE_VAR in environ:
        raise CovenError(
            f"save writes the memory store; this session has {ROLE_VAR} set, so send the fact to "
            "the general manager"
        )
    parts = _entry_parts(entry)
    _check_message(message)
    data = None if source is None else _read_source(source)
    if not store.is_store(store_path):
        raise CovenError(
            f"{store_path} is not a coven memory store; run coven memory init --path "
            f"{shlex.quote(str(store_path))}"
        )
    git_dir = store.git_dir(store_path)
    store.require_writable(git_dir)
    try:
        with _one_save_at_a_time(git_dir):
            _check_store_is_ready(store_path, git_dir, entry)
            _check_on_disk(store_path, parts)
            _check_nothing_is_lost(store_path, entry, data)
            _write_and_commit(store_path, entry, data, message)
    except OSError as error:
        raise CovenError(f"cannot save {entry}: {error}") from error
