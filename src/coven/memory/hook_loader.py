"""A script of the plugin's `hooks/` folder, loaded by path.

Hooks run under `python3 -I` and are not a package, so the CLI cannot import them; loading the file
keeps one copy of what a hook and a command have to agree on.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from coven.errors import CovenError


def load_hook(file: Path) -> ModuleType:
    """The hook at `file` as a module, loaded without writing bytecode next to the hook files."""
    spec = importlib.util.spec_from_file_location(f"coven_{file.stem}", file)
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
