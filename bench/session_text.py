"""How many characters coven's SessionStart hooks add to a session, for the checkout it is in.

Run it from anywhere, with the system `python3`:

    python3 bench/session_text.py

It runs the commands of `hooks/hooks.json` as `hook_cost.py` does: a made-up HOME with a store that
has no entry, and an environment of PATH and HOME only. The memory block names the store's folder,
so the temporary home is counted as `HOME_AS_COUNTED`: the figure is the same on every machine.
"""

import json
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from hook_cost import (
    CALL_TIMEOUT,
    HOOKS_JSON,
    PLUGIN_ROOT_VAR,
    REPO,
    prepare_store_without_guard,
    run_reaped,
)

HOME_AS_COUNTED = "/home/user"
PROJECT = "shop"


def _added_text(command: str, home: Path, project: Path) -> str:
    """What one hook adds. A hook that adds nothing failed open, and that is no measurement."""
    words = shlex.split(command)
    payload = {"session_id": "bench", "cwd": str(project), "hook_event_name": "SessionStart"}
    try:
        done = run_reaped(
            words,
            timeout=CALL_TIMEOUT,
            input=json.dumps({**payload, "source": "startup"}),
            env={"PATH": os.environ["PATH"], "HOME": str(home)},
            cwd=project,
        )
        text = json.loads(done.stdout)["hookSpecificOutput"]["additionalContext"]
    except (subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        text = None
    if not isinstance(text, str):
        raise SystemExit(f"bench: {Path(words[-1]).stem} added no text")
    return text.replace(str(home), HOME_AS_COUNTED)


def measure(hooks_json: Path = HOOKS_JSON) -> dict[str, int]:
    """The characters that each SessionStart hook adds, by the name of its script."""
    entries = json.loads(hooks_json.read_text(encoding="utf-8"))["hooks"]["SessionStart"]
    commands = [
        hook["command"].replace(PLUGIN_ROOT_VAR, str(REPO))
        for entry in entries
        for hook in entry["hooks"]
    ]
    with tempfile.TemporaryDirectory(prefix="session-text-") as folder:
        home, project = Path(folder) / "home", Path(folder) / PROJECT
        home.mkdir()
        project.mkdir()
        prepare_store_without_guard(home)
        return {
            Path(shlex.split(command)[-1]).stem: len(_added_text(command, home, project))
            for command in commands
        }


def main() -> int:
    lengths = measure()
    parts = ", ".join(f"{name} {length}" for name, length in lengths.items())
    print(f"session start text: {sum(lengths.values())} characters ({parts})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
