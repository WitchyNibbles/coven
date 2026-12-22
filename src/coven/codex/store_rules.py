"""The Codex rule that lets `coven memory save` and `sync` run without asking.

coven only prints it: the user puts it in the rules folder, and Codex reads it at its next start.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from coven.errors import CovenError
from coven.proc import run_reaped

TIMEOUT: Final = 30.0
# Codex's workspace-write sandbox writes here; TMPDIR is added to it.
TEMPORARY: tuple[str, ...] = (os.path.join(os.sep, "tmp"),)
INTERPRETERS: Final = ("python3", "bash", "sh", "node")
SAVE: Final = ("memory", "save", "x")
# What the two lines must not let out: a program that is only called `coven`, another command of it.
TOO_WIDE: Final = (("/nonexistent/coven", *SAVE), ("coven", "approve", "x"))


def installed_coven() -> Path | None:
    """The `coven` on PATH, as an absolute path."""
    found = shutil.which("coven")
    return None if found is None else Path(found).absolute()


def rules_text(coven: Path) -> str:
    # Without the first line any file called `coven` matches the rule and leaves the sandbox.
    path = json.dumps(str(coven), ensure_ascii=False)
    return (
        f'host_executable(name = "coven", paths = [{path}])\n'
        'prefix_rule(pattern = ["coven", "memory", ["save", "sync"]], decision = "allow")\n'
    )


def rules_file(home: Path) -> Path:
    """Where the user puts the rule."""
    return home / "rules/coven.rules"


def report(home: Path, folder: Path, coven: Path | None) -> tuple[list[str], bool]:
    """What the rules let a session in `folder` write, and whether doctor fails for it."""
    files = _rule_files(home, folder)
    if unreadable := _unreadable(home, files):
        return unreadable, True

    def allowed(*command: str) -> bool:
        return bool(files) and _decision(home, files, command) == "allow"

    lines, failed = _store_writes(home, folder, coven, allowed)
    if ran := [name for name in INTERPRETERS if allowed(name, "x")]:
        lines.append(
            f"a rule lets {', '.join(ran)} run outside the sandbox in {folder}; "
            "the guard cannot see what a script does"
        )
    return lines, failed


def _store_writes(
    home: Path, folder: Path, coven: Path | None, allowed: Callable[..., bool]
) -> tuple[list[str], bool]:
    wide = any(allowed(*command) for command in TOO_WIDE)
    lines = (
        ["Store writes: the rules let more than coven's two memory commands out of the sandbox"]
        if wide
        else []
    )
    if coven is None or _changeable(coven, folder):
        lines.append(f"Store writes: no rule for {coven or 'coven'}, which Codex could change")
    elif wide:
        lines += _text(home, coven)
    elif allowed("coven", *SAVE):
        lines.append("Store writes: without asking")
    else:
        lines += ["Store writes: Codex asks or refuses", *_text(home, coven)]
    return lines, wide


def _text(home: Path, coven: Path) -> list[str]:
    return [
        "To let `coven memory save` and `coven memory sync` run without asking, "
        f"put in {rules_file(home)}; Codex reads it at its next start:",
        *rules_text(coven).splitlines(),
    ]


def _changeable(coven: Path, folder: Path) -> bool:
    """Whether a session in `folder` could write the program, or what the link leads to."""
    temporary = [*TEMPORARY, *filter(None, [os.environ.get("TMPDIR")])]
    writable = [root.resolve() for root in (folder, *map(Path, temporary))]
    # The link itself: its folder resolved, its name kept.
    places = (coven.parent.resolve() / coven.name, coven.resolve())
    return any(place.is_relative_to(root) for place in places for root in writable)


def _rule_files(home: Path, folder: Path) -> tuple[Path, ...]:
    """Home before project, by name: Codex's order, where a later `host_executable` wins."""
    found = (
        path.resolve()
        for rules in (home / "rules", folder / ".codex/rules")
        for path in sorted(rules.glob("*.rules"))
    )
    return tuple(dict.fromkeys(found))


def _unreadable(home: Path, files: Sequence[Path]) -> list[str]:
    lines = []
    for file in files:
        done = _execpolicy(home, [file], ("coven", *SAVE))
        if done.returncode != 0:
            said = done.stderr.splitlines()
            reason = next((line for line in said if line.startswith("Error:")), None)
            lines.append(
                f"Store writes: unknown, Codex cannot read {file}: "
                f"{reason or f'exit {done.returncode}'}"
            )
    return lines


def _decision(home: Path, files: Sequence[Path], command: Sequence[str]) -> str | None:
    """The strictest decision of the rules that match `command`; None when none does."""
    done = _execpolicy(home, files, command)
    try:
        answer = json.loads(done.stdout) if done.returncode == 0 else None
    except json.JSONDecodeError:
        answer = None
    if not isinstance(answer, dict) or not isinstance(answer.get("decision"), str | None):
        raise CovenError(f"codex execpolicy check gave no answer (exit {done.returncode})")
    return answer.get("decision")


def _execpolicy(
    home: Path, files: Sequence[Path], command: Sequence[str]
) -> subprocess.CompletedProcess[str]:
    rules = [part for file in files for part in ("--rules", str(file))]
    argv = ["codex", "execpolicy", "check", "--resolve-host-executables", *rules, "--", *command]
    try:
        return run_reaped(
            argv, cwd=home, timeout=TIMEOUT, env={**os.environ, "CODEX_HOME": str(home)}
        )
    except FileNotFoundError as error:
        raise CovenError("codex not found on PATH") from error
    except subprocess.TimeoutExpired as error:
        raise CovenError(f"codex execpolicy check did not answer in {TIMEOUT:g} s") from error
