"""The one command line with which a Codex session saves to and syncs the memory store.

Codex's sandbox keeps the store read-only, and the rule that lets a command out of it names a whole
command line, not `coven`: PATH would pick the program for a bare name, and `bin/coven` takes
`python3`, `git` and `gh` from PATH too. So the line starts with `/usr/bin/env`, a PATH of system
folders, and coven by its absolute path.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Final

from coven import paths, settings

# The same on every machine and in every shell, so that a session and doctor build the same line
# whatever their own PATH is.
PINNED_PATH: Final = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"


def pinned_coven() -> Path | None:
    """The `coven` the line names: the shim of `coven setup`, else the one on PATH."""
    shim = settings.shim_file()
    if shim.is_file():
        return shim.absolute()
    found = shutil.which("coven")
    return None if found is None else Path(found).absolute()


def command_start(coven: Path) -> tuple[str, str, str]:
    """What runs `coven` outside the sandbox when the rule is there; its arguments follow."""
    return ("/usr/bin/env", f"PATH={PINNED_PATH}", str(coven))


def started_coven(coven: Path) -> Path | None:
    """The program behind `coven`: the `bin/coven` its shim starts (None when it starts none), or
    `coven` itself when that is no shim."""
    try:
        text = coven.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return coven
    return settings.started_by_shim(text) if settings.is_coven_shim(text) else coven


def starts_this_version(coven: Path) -> bool:
    """Whether the line runs a `bin/coven` that holds what this version's does. The shim starts
    the installed plugin, also when a newer clone asks, and an older `bin/coven` lets python import
    from the folder a session writes."""
    started = started_coven(coven)
    try:
        ours = (paths.root() / "bin" / "coven").read_bytes()
        return started is not None and started.read_bytes() == ours
    except OSError:
        return False
