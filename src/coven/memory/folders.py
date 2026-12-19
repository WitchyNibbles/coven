"""Which folders and files of the memory store a read looks at.

The entries are the `.md` files directly in `user/`, `systems/` and `projects/<key>/` (every
project folder when asked), minus the indexes. A folder that is absent or is a link is left out
and never followed; a folder the system refuses to show is an error, never "absent".
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Final

from coven.errors import CovenError
from coven.memory import entries

FLAT_FOLDERS: Final = ("user", "systems")
PROJECTS: Final = "projects"
ENTRY_SUFFIX: Final = ".md"


def unreadable(path: Path, error: OSError) -> CovenError:
    """The error for a path the system refuses to read."""
    return CovenError(f"cannot read {path}: {error.strerror or error}")


def real_folder(path: Path) -> bool:
    """Whether `path` is a folder and not a link.

    False when it is absent (nothing there, or a file where a folder would have to be) and when
    it is a link or anything but a folder. `CovenError` when the system refuses to say: `Path.is_dir`
    cannot be used, as it answers False for a folder it may not look at.
    """
    try:
        mode = os.lstat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as error:
        raise unreadable(path, error) from error
    return stat.S_ISDIR(mode)


def _is_entry(item: os.DirEntry[str]) -> bool:
    """A real file (a link is not followed) named like an entry."""
    return (
        item.name.endswith(ENTRY_SUFFIX)
        and item.name not in entries.NOT_ENTRIES
        and item.is_file(follow_symlinks=False)
    )


def entry_files(folder: Path) -> list[Path]:
    """The entries directly in `folder`, by name; none when it is absent or is a link."""
    if not real_folder(folder):
        return []
    try:
        with os.scandir(folder) as scan:
            names = sorted(item.name for item in scan if _is_entry(item))
    except OSError as error:
        raise unreadable(folder, error) from error
    return [folder / name for name in names]


def _all_projects(projects: Path) -> list[Path]:
    try:
        with os.scandir(projects) as scan:
            names = sorted(item.name for item in scan if item.is_dir(follow_symlinks=False))
    except OSError as error:
        raise unreadable(projects, error) from error
    return [projects / name for name in names]


def _project_folders(root: Path, key: str, *, everywhere: bool) -> list[Path]:
    projects = root / PROJECTS
    if not real_folder(projects):
        return []
    if everywhere:
        return _all_projects(projects)
    return [projects / key] if key else []


def entry_paths(root: Path, key: str, *, everywhere: bool) -> Iterator[Path]:
    """The entries of `user/`, `systems/` and the project `key`, or of every project."""
    for name in FLAT_FOLDERS:
        yield from entry_files(root / name)
    for folder in _project_folders(root, key, everywhere=everywhere):
        yield from entry_files(folder)
