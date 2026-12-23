"""The project key, from `hooks/project_key.py`: the one file that says how coven names a project."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from types import ModuleType

from coven import paths
from coven.memory.hook_loader import load_hook


@cache
def _hook_module() -> ModuleType:
    """The hook's key module, loaded once."""
    return load_hook(paths.root() / "hooks" / "project_key.py")


def project_key(cwd: Path) -> str:
    """The key of the project `cwd` belongs to: a worktree has its main checkout's key."""
    key: str = _hook_module().project_key(cwd)
    return key


def normalise(name: str) -> str:
    """coven's key form of a folder name."""
    form: str = _hook_module().normalise(name)
    return form
