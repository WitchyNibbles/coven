"""The Codex rule that lets coven's memory save and sync run without asking.

coven only prints it: the user puts it in the rules folder, and Codex reads it at its next start.

The rule names one command line, not `coven`: PATH would pick the program for a bare name, and
`bin/coven` takes `python3`, `git` and `gh` from PATH too. So the line starts with `/usr/bin/env`,
a PATH of system folders, and coven by its absolute path.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from coven import settings
from coven.codex import runner
from coven.doctor import PYTHON_MINIMUM
from coven.errors import CovenError
from coven.proc import run_reaped

# Codex's workspace-write sandbox writes here; TMPDIR is added to it.
TEMPORARY: tuple[str, ...] = (os.path.join(os.sep, "tmp"),)
INTERPRETERS: Final = ("python3", "bash", "sh", "node")
SAVE: Final = ("memory", "save", "x")
# The same on every machine and in every shell, so that a session and doctor build the same line
# whatever their own PATH is.
PINNED_PATH: Final = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
# Where the programs of that line are looked up; tests point it at stand-ins.
SEARCHED: str = PINNED_PATH
ROOT_MARKER: str = ".git"  # what makes a folder the root of its project


def pinned_coven() -> Path | None:
    """The `coven` the rule names: the shim of `coven setup`, else the one on PATH."""
    shim = settings.shim_file()
    if shim.is_file():
        return shim.absolute()
    found = shutil.which("coven")
    return None if found is None else Path(found).absolute()


def command_start(coven: Path) -> tuple[str, str, str]:
    """What runs `coven` outside the sandbox when the rule is there; its arguments follow."""
    return ("/usr/bin/env", f"PATH={PINNED_PATH}", str(coven))


def rules_text(coven: Path) -> str:
    pattern = [*command_start(coven), "memory", ["save", "sync"]]
    return f'prefix_rule(pattern = {json.dumps(pattern, ensure_ascii=False)}, decision = "allow")\n'


def _too_wide(coven: Path | None) -> list[tuple[str, ...]]:
    """What the rule must not let out: a program found by its name, another command of coven."""
    commands = [("coven", *SAVE), ("/nonexistent/coven", *SAVE), ("coven", "approve", "x")]
    if coven is not None:
        commands.append((*command_start(coven), "approve", "x"))
    return commands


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
    wide = any(allowed(*command) for command in _too_wide(coven))
    lines = (
        ["Store writes: the rules let more than coven's two memory commands out of the sandbox"]
        if wide
        else []
    )
    if coven is None or _changeable(coven, folder):
        line, unsafe = _without_rule(coven, folder, allowed)
        return [*lines, line], wide or unsafe
    if missing := _missing_programs():
        *first, last = SEARCHED.split(os.pathsep)
        folders = f"{', '.join(first)} or {last}" if first else last
        line = f"Store writes: no {missing} in {folders}, so the rule would not run coven"
        return [*lines, line], wide
    if wide:
        lines += _text(home, coven)
    elif allowed(*command_start(coven), *SAVE):
        lines.append("Store writes: without asking")
    else:
        lines += ["Store writes: Codex asks or refuses", *_text(home, coven)]
    return lines, wide


def _without_rule(
    coven: Path | None, folder: Path, allowed: Callable[..., bool]
) -> tuple[str, bool]:
    """What to say of a `coven` that gets no rule, and whether a rule lets it out all the same."""
    if coven is not None and allowed(*command_start(coven), *SAVE):
        return (
            "Store writes: a rule lets a program that Codex can change run outside the sandbox: "
            f"{coven}"
        ), True
    line = f"Store writes: no rule for {coven or 'coven'}, which Codex could change"
    # `coven setup` puts its shim under the home folder, so a project folder has a rule for it.
    if coven is not None and folder.resolve() == Path.home().resolve():
        line += "; run this from a project folder"
    return line, False


def _missing_programs() -> str:
    """What coven would not find under the rule's PATH, as words that follow "no"; "" when it
    finds both."""
    python = shutil.which("python3", path=SEARCHED)
    missing = (
        [] if python and _recent(python) else ["python3 {}.{} or later".format(*PYTHON_MINIMUM)]
    )
    if shutil.which("git", path=SEARCHED) is None:
        missing.append("git")
    return " and no ".join(missing)


def _recent(python: str) -> bool:
    check = f"import sys; raise SystemExit(sys.version_info < {PYTHON_MINIMUM})"
    try:
        done = run_reaped([python, "-I", "-c", check], timeout=runner.TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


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
    layers = [home / "rules", *(place / ".codex/rules" for place in _project_folders(folder))]
    found = (path.resolve() for rules in layers for path in sorted(rules.glob("*.rules")))
    return tuple(dict.fromkeys(found))


def _project_folders(folder: Path) -> list[Path]:
    """`folder` and its parents up to its repo's root, the root first; `folder` alone outside one."""
    start = folder.resolve()
    chain = [start, *start.parents]
    for depth, place in enumerate(chain):
        if (place / ROOT_MARKER).exists():
            return chain[depth::-1]
    return chain[:1]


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
    check = ("execpolicy", "check", "--resolve-host-executables", *rules, "--", *command)
    try:
        return runner.run(home, *check)
    except FileNotFoundError as error:
        raise CovenError("codex not found on PATH") from error
    except subprocess.TimeoutExpired as error:
        limit = f"{runner.TIMEOUT:g} s"
        raise CovenError(f"codex execpolicy check did not answer in {limit}") from error
