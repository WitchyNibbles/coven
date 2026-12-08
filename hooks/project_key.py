"""The project key: the name coven files a repo's memory and handoffs under.

Not a hook itself: `memory_context.py` loads it by path (hooks run under `python3 -I` and are not
a package, so they cannot import each other or `coven`).
"""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType


def _load_support() -> ModuleType:
    """hook_support: the module a hook already imported, else the file next to this one, loaded by
    path. The CLI loads this file too, for `normalise`: neither its sys.path nor its modules may
    change for that."""
    loaded = sys.modules.get("hook_support")
    if loaded is not None:
        return loaded
    path = Path(__file__).resolve().with_name("hook_support.py")
    spec = importlib.util.spec_from_file_location("coven_hook_support_of_project_key", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook_support = _load_support()

GIT_TIMEOUT = 2  # seconds: a SessionStart hook must never hang a session


def project_key(cwd: Path) -> str:
    """The folder name of the main checkout of the repo holding `cwd`, lowercased, spaces as `-`.

    A worktree maps to the checkout that owns it. Outside git, in a folder git cannot read or when
    git is missing, the key is the name of `cwd` itself.
    """
    return normalise(_main_checkout_name(cwd) or Path(os.path.abspath(cwd)).name)


def _main_checkout_name(cwd: Path) -> str | None:
    # --path-format needs git 2.31; older gits print the path relative to cwd, resolved below.
    for options in (["--path-format=absolute", "--git-common-dir"], ["--git-common-dir"]):
        common = git_output(cwd, ["rev-parse", *options])
        if common:
            return Path(os.path.abspath(Path(cwd) / common)).parent.name or None
    return None


def git_output(cwd: Path, args: list[str]) -> str | None:
    """The trimmed stdout of `git -C cwd <args>`; None when git is missing, fails or says nothing."""
    try:
        done = hook_support.run_reaped_bytes(["git", "-C", str(cwd), *args], timeout=GIT_TIMEOUT)
        output = done.stdout.decode().strip()
    except (OSError, subprocess.TimeoutExpired, ValueError):  # ValueError: output not UTF-8
        return None
    return output if done.returncode == 0 and output else None


def normalise(name: str) -> str:
    """coven's key form of a folder name; `coven memory adopt` renames store folders to it."""
    return name.lower().replace(" ", "-")
