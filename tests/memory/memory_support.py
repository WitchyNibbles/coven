"""Helpers shared by the memory tests (imported by name: `tests/` has no packages)."""

import contextlib
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from support import PROC_LINE as PROC_LINE
from support import load_module, neutral_hook

from coven.memory import store

HOOKS = Path(__file__).resolve().parents[2] / "hooks"
NOT_AS_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")


@contextlib.contextmanager
def read_only(root: Path) -> Iterator[None]:
    """`root` and everything in it refuses writes, as the store does inside Codex's sandbox."""
    modes = {p: p.stat().st_mode for p in [root, *root.rglob("*")] if not p.is_symlink()}
    try:
        for path, mode in modes.items():
            path.chmod(mode & ~0o222)
        yield
    finally:
        for path, mode in modes.items():
            path.chmod(mode)


def use_store(path: Path) -> None:
    """Make `path` the store of the CLI, in the test's own home."""
    config = Path(os.environ["HOME"]) / ".config/coven"
    config.mkdir(parents=True, exist_ok=True)
    (config / "config.json").write_text(f'{{"memory_path": "{path}"}}')


def install_shim() -> Path:
    """A shim of `coven setup` in the test's own home; it is named, never run."""
    shim = Path(os.environ["HOME"]) / ".local/bin/coven"
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text("#!/bin/sh\n")
    shim.chmod(0o755)
    return shim


def refusal_in_codex(store_path: Path, coven: Path, command: str) -> str:
    """What `coven memory <command>` says of a read-only store."""
    return (
        f"coven: the store is read-only here ({store_path / '.git'}: Permission denied), so nothing "
        "was changed; in Codex run this with the same arguments: /usr/bin/env "
        f"PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin {coven} memory {command}\n"
    )


def load_hook(name: str) -> ModuleType:
    """A script of the repo's hooks folder, loaded by path (hooks are not a package)."""
    return load_module(HOOKS / f"{name}.py", f"coven_test_{name}")


class Lab:
    """Stores, clones and a local bare remote under one test folder. All git is local."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.remote = root / "remote.git"

    def git(self, cwd: Path, *args: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
        )
        return done.stdout

    def make_remote(self) -> Path:
        self.git(self.root, "init", "--bare", "-q", str(self.remote))
        return self.remote

    def store(self, name: str = "store", remote: Path | None = None) -> Path:
        """An initialised store with a neutral hook."""
        path = self.root / name
        store.init_store(path, str(remote) if remote else None)
        neutral_hook(path)
        return path

    def clone(self, name: str) -> Path:
        """A clone of the bare remote with a neutral hook."""
        path = self.root / name
        self.git(self.root, "clone", "-q", str(self.remote), str(path))
        store.install_hook(path)
        neutral_hook(path)
        return path

    @staticmethod
    def write(
        root: Path, relative: str, name: str, description: str, body: str = "Body.\n"
    ) -> None:
        """Write an entry. `name` and `description` sit two lines apart, so two clones can change
        one each without their edits touching."""
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            f"---\nname: {name}\nmetadata:\n  type: user\ndescription: {description}\n---\n{body}"
        )

    def commit(self, root: Path, message: str = "change") -> None:
        """Stage everything and commit; the store's hook runs."""
        self.git(root, "add", "-A")
        self.git(root, "commit", "-q", "-m", message)
