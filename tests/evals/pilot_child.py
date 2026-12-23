"""Runs the pilot's commands from the real `evals/`, so their lines are measured, on the copy of the
harness that a test made: `pilot_child.py <copy> <command> ...`

Before any code of the pilot runs, this process loses the way to anything beyond this machine, and
the door to the API is set to a closed port of it. It stops unless the door is closed.

A test that has to change how the harness behaves writes that to `<copy>/pilot_setup.py`.
"""

import inspect
import ipaddress
import runpy
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

EVALS = Path(__file__).resolve().parents[2] / "evals"
CLOSED = "127.0.0.1:9"
SETUP = "pilot_setup.py"


def _on_this_machine(host: object) -> bool:
    try:
        return host == "localhost" or ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        return False


def _stay_here(event: str, args: tuple[object, ...]) -> None:
    """An audit hook: no name is looked up and no address connected beyond this machine."""
    if event == "socket.getaddrinfo":
        host = args[0]
    elif event == "socket.connect" and isinstance(args[1], tuple):
        host = args[1][0]
    else:  # a unix socket has a path for an address
        return
    if not _on_this_machine(host):
        raise PermissionError(f"pilot_child: {host} is not this machine")


def _require_closed(box: ModuleType) -> None:
    default = inspect.signature(box.door).parameters["allowed"].default
    if (box.API, default) != (CLOSED, CLOSED):
        sys.exit(f"pilot_child: the door to the API is open: {box.API}, {default}")


def _replace(module: ModuleType, name: str, value: object) -> None:
    getattr(module, name)  # a name that is gone would leave the command on the real one
    setattr(module, name, value)


def _look_at(copy: Path) -> None:
    """Makes `copy` the repo that the commands freeze, compare and take the tasks from."""
    from pilot import campaign, fixtures, play, preflight

    for module in (campaign, play, preflight):
        _replace(module, "REPO", copy)
    for module in (fixtures, preflight):
        _replace(module, "TASKS", copy / "evals" / "pilot" / "tasks")
    _replace(fixtures, "CHECKS", copy / "evals" / "pilot" / "checks")


def main(copy: Path, words: Sequence[str]) -> int:
    sys.addaudithook(_stay_here)
    sys.path[0] = str(EVALS)  # as when `evals/run_pilot.py` itself is run
    from pilot import box

    _replace(box, "API", CLOSED)
    # the default was bound when `door` was defined, and every user of the door has this function
    box.door.__wrapped__.__defaults__ = (CLOSED,)
    _require_closed(box)
    _look_at(copy)
    if (copy / SETUP).is_file():
        runpy.run_path(str(copy / SETUP))
        _require_closed(box)
    import run_pilot

    return run_pilot.main(words)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
