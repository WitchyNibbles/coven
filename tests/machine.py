"""The fixed machine the hook tests see, so that no verdict depends on the one they run on.

A guard lists real folders to learn what a glob stands for. The number of processes, or of files in
/tmp, then decides a test: a runner with 2,000 processes turned `ls /proc/*/fd` from allowed to
refused. `fixed_machine` replaces `os.scandir`, which `glob`, `pathlib` and `path_walk` all list
with, for the calls made in the test's own process:

- a folder in the test's `tmp_path`, in this checkout or in Python's own folders is listed for real;
- a folder of `FOLDERS` has the listing written there, and one of `ABSENT` is not there. Nor is a
  folder with a pattern in its path (`/tmp/.*`), which a walk asks for by the pattern's own text,
  nor one below a folder that the table has empty (`/tmp/x`) or next to `tmp_path`;
- a folder above `tmp_path` also holds the way down to it, and nothing else that is not in the table;
- any other folder fails the test. Add it to the table, or use a scratch folder.

What it does not cover: a hook that a test starts as a subprocess lists the real machine, and so
does a call at import time. Only listings are fixed: whether one named path exists, or is a link,
is still read from the disk. `os.listdir` is not replaced. A folder given as an open descriptor is
listed for real (`shutil.rmtree` lists that way).

As with `isolation.py`, `tests/hooks/conftest.py` binds the fixture by name:

    fixed_machine = machine.fixed_machine
"""

import os
import re
import sysconfig
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

import pytest
from support import REPO


class Kind(Enum):
    FILE = auto()
    FOLDER = auto()
    LINK_TO_FILE = auto()
    LINK_TO_FOLDER = auto()


type Listing = Mapping[str, Kind]

# Only names that every Linux has: the disk is still asked about each one (is it a link?).
FOLDERS: dict[str, Listing] = {
    "/": dict.fromkeys(("dev", "etc", "home", "proc", "srv", "tmp", "usr", "var"), Kind.FOLDER),
    "/dev": {
        "fd": Kind.LINK_TO_FOLDER,
        "null": Kind.FILE,
        "pts": Kind.FOLDER,
        "shm": Kind.FOLDER,
        "stderr": Kind.LINK_TO_FILE,
        "stdin": Kind.LINK_TO_FILE,
        "stdout": Kind.LINK_TO_FILE,
        "tty": Kind.FILE,
    },
    "/dev/shm": {},
    "/proc": {
        "1": Kind.FOLDER,
        "cpuinfo": Kind.FILE,
        "self": Kind.LINK_TO_FOLDER,
        "sys": Kind.FOLDER,
    },
    "/srv": {},
    "/tmp": {},
    "/usr": dict.fromkeys(("bin", "lib", "local", "share"), Kind.FOLDER),
}
# Made-up folders that rows name, which the fixed machine does not have.
ABSENT = frozenset(
    {
        "/home/user/proj/.claude/w",
        "/home/user/proj/.claude/worktrees",
        "/home/user/proj/.claude/worktrees/x",
        "/home/user/project",
        "/codex",
        "/p/.claude",
        *(f"/{name}/codex" for name in FOLDERS["/"]),  # `/*/codex`
        "/work",
    }
)
ABSENT_TEXT = "not on the fixed machine of tests/machine.py"
A_PATTERN = re.compile(r"[^/]*[*?\[$`][^/]*")  # a whole name that holds a pattern's character
# The library folders, not `sys.prefix`: that is /usr for a system's own Python.
PYTHON_FOLDERS = tuple(
    {
        os.path.realpath(folder)
        for folder in map(sysconfig.get_path, ("stdlib", "platstdlib", "purelib", "platlib"))
    }
)


@dataclass(frozen=True)
class Entry:
    """What `os.scandir` yields, for a name of the table."""

    name: str
    path: str
    kind: Kind

    def is_symlink(self) -> bool:
        return self.kind in (Kind.LINK_TO_FILE, Kind.LINK_TO_FOLDER)

    def is_dir(self, *, follow_symlinks: bool = True) -> bool:
        return self.kind is Kind.FOLDER or (follow_symlinks and self.kind is Kind.LINK_TO_FOLDER)

    def is_file(self, *, follow_symlinks: bool = True) -> bool:
        return self.kind is Kind.FILE or (follow_symlinks and self.kind is Kind.LINK_TO_FILE)


def _is_in(folder: str, root: str) -> bool:
    return f"{folder}/".startswith(f"{root.rstrip('/')}/")


def _resolved(written: str) -> str:
    """`os.path.realpath`, which asks the disk about each name, also past one that is not there. A
    costly walk lists thousands of folders deep below a pattern, so stop at a pattern nothing is
    named by: no link can follow."""
    pattern = A_PATTERN.search(written)
    if pattern is None or os.path.lexists(written[: pattern.end()]):
        return os.path.realpath(written)
    return os.path.join(
        os.path.realpath(written[: pattern.start()] or "."), written[pattern.start() :]
    )


def _fixed_listing(folder: str, scratch: str) -> Listing | None:
    """What the fixed machine has in `folder`; None when neither the table nor the way to `scratch`
    knows it."""
    listing = FOLDERS.get(folder)
    if not _is_in(scratch, folder):
        return listing
    way = os.path.relpath(scratch, folder).partition("/")[0]
    return {**(listing or {}), way: Kind.FOLDER}


def _is_below_an_empty_folder(folder: str, scratch: str) -> bool:
    """Whether the nearest folder above that is known to hold all its names is empty: one of the
    table, or the one `scratch` is in, which holds only `scratch`. A folder further up the way to
    `scratch` does not answer: where that way goes depends on the machine's TMPDIR."""
    for above in map(str, Path(folder).parents):
        if above in FOLDERS:
            return not FOLDERS[above]
        if above == os.path.dirname(scratch):
            return True
    return False


@pytest.fixture(autouse=True)
def fixed_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A listing never comes from a folder of the machine; one nobody wrote down fails the test."""
    real_scandir = os.scandir
    scratch = os.path.realpath(tmp_path)
    listed_for_real = (scratch, os.path.realpath(REPO), *PYTHON_FOLDERS)

    def scandir(
        path: str | bytes | os.PathLike[str] | int = ".",
    ) -> AbstractContextManager[Iterator[os.DirEntry[str] | os.DirEntry[bytes] | Entry]]:
        if isinstance(path, int):
            return real_scandir(path)
        written = os.fsdecode(path)
        folder = _resolved(written)
        if any(_is_in(folder, root) for root in listed_for_real):
            return real_scandir(path)
        # As written first: a folder of the table may itself be a link on this machine.
        for name in (os.path.abspath(written), folder):
            listing = _fixed_listing(name, scratch)
            if listing is not None:
                entries = [
                    Entry(each, os.path.join(written, each), kind) for each, kind in listing.items()
                ]
                return nullcontext(iter(entries))
            if name in ABSENT:
                raise FileNotFoundError(2, ABSENT_TEXT, written)
        # Only where the path really leads: a link named like a pattern may lead to a real folder.
        if A_PATTERN.search(folder) or _is_below_an_empty_folder(folder, scratch):
            raise FileNotFoundError(2, ABSENT_TEXT, written)
        # Not an Exception, so no hook's `except Exception` or `except OSError` can swallow it.
        pytest.fail(
            f"the code under test lists {written} (really {folder}), a folder of this machine: add"
            " it to FOLDERS or ABSENT in tests/machine.py, or use a scratch folder under tmp_path"
        )

    monkeypatch.setattr(os, "scandir", scandir)
