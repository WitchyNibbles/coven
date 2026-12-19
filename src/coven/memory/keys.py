"""The project key, from `hooks/project_key.py`: the one file that says how coven names a project.

Hooks run under `python3 -I` and are not a package, so the CLI loads the file by path.
"""

from __future__ import annotations

import importlib.util
import sys
from functools import cache
from pathlib import Path
from types import ModuleType

from coven import paths
from coven.errors import CovenError


@cache
def _hook_module() -> ModuleType:
    """The hook's key module, loaded once and without writing bytecode next to the hook files."""
    file = paths.root() / "hooks" / "project_key.py"
    spec = importlib.util.spec_from_file_location("coven_project_key", file)
    if spec is None or spec.loader is None:
        raise CovenError(f"cannot load {file}")
    module = importlib.util.module_from_spec(spec)
    # The plugin folder stays as it was installed: no bytecode next to the hook files.
    old, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = old
    return module


def project_key(cwd: Path) -> str:
    """The key of the project `cwd` belongs to: a worktree has its main checkout's key."""
    key: str = _hook_module().project_key(cwd)
    return key


def normalise(name: str) -> str:
    """coven's key form of a folder name."""
    form: str = _hook_module().normalise(name)
    return form
