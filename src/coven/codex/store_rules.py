"""The Codex rule that lets coven's memory save and sync run without asking.

coven only prints it: the user puts it in the rules folder, and Codex reads it at its next start.
The command line it is for, and why it is a whole line, are in `pinned.py`. `shell_problem` asks
whether a session can change what else runs outside the sandbox: the shell that starts that line, and
Codex's hooks, and the programs that are run there by name.
"""

from __future__ import annotations

import json
import os
import pwd
import shutil
import subprocess
import tomllib
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Final

from coven import paths, settings
from coven.codex import pinned, runner
from coven.config import config_file, load_config
from coven.doctor import PYTHON_MINIMUM
from coven.errors import CovenError
from coven.memory import store
from coven.proc import run_reaped

# Codex's workspace-write sandbox writes here; TMPDIR is added to it.
TEMPORARY: tuple[str, ...] = (os.path.join(os.sep, "tmp"),)
INTERPRETERS: Final = ("python3", "bash", "sh", "node")
SAVE: Final = ("memory", "save", "x")
# Where the programs of that line are looked up; tests point it at stand-ins.
SEARCHED: str = pinned.PINNED_PATH
ROOT_MARKER: str = ".git"  # what makes a folder the root of its project
# What doctor adds where a session in the home folder could write what one in a project cannot.
FROM_A_PROJECT: Final = "; start Codex in a project folder, and run this check there"
OUT_OF_REACH: Final = (
    "; keep it out of `writable_roots`, and start Codex in a folder that does not hold it"
)
PYTHON_NEEDED: Final = "{}.{} or later".format(*PYTHON_MINIMUM)
# The login shells Codex 0.179.0 uses as they are (`shell-command/src/shell_detect.rs`).
LOGIN_SHELLS: Final = ("bash", "zsh", "sh")
# What coven's hook and the pinned line look up on the pinned PATH, outside the sandbox.
PINNED_PROGRAMS: Final = ("python3", "git")
# What a login shell reads before the line (bash(1) INVOCATION, zsh(1) STARTUP/SHUTDOWN FILES),
# `.bashrc`, which the first of them mostly reads, and the config by which `sync`'s ssh may start a
# program (`ProxyCommand`).
HOME_FILES: Final = (".bash_profile", ".bash_login", ".profile", ".bashrc", ".ssh/config")
ZSH_STARTUP: Final = (".zshenv", ".zprofile", ".zlogin")
SHOWN: Final = 3  # the files one line of doctor names
MAX_LINKS: Final = 40  # what Linux follows in one path


def rules_text(coven: Path) -> str:
    pattern = [*pinned.command_start(coven), "memory", ["save", "sync"]]
    return f'prefix_rule(pattern = {json.dumps(pattern, ensure_ascii=False)}, decision = "allow")\n'


def _too_wide(coven: Path | None) -> list[tuple[str, ...]]:
    """What the rule must not let out: a program found by its name, another command of coven."""
    commands = [("coven", *SAVE), ("/nonexistent/coven", *SAVE), ("coven", "approve", "x")]
    if coven is not None:
        commands.append((*pinned.command_start(coven), "approve", "x"))
    return commands


def shell_problem(home: Path, folder: Path) -> str | None:
    """What to say when a session in `folder` could choose or change what Codex runs outside the
    sandbox beside a pinned command; None when it cannot.

    Codex starts hooks, and what a rule lets out, with the account's login shell when that is bash,
    zsh or sh, else with the first `bash` on the PATH it was started with (0.179.0, `shell_detect.rs`
    and `core/src/session/mod.rs`). A command that names another shell from PATH gets no release
    from a rule (`exec_policy`). Whatever the shell, its startup files and the user's other hooks run
    programs there by name, so PATH is walked for every login shell, up to the first `bash`.
    `CovenError` when the config of `home` does not say which folders it adds."""
    roots = _writable(home, folder)
    shell = login_shell()
    if shell and _changeable(shell, roots):
        return (
            f"Outside the sandbox: a session can change {shell}, the login shell that starts "
            "Codex's hooks and allowed commands; use a bash, zsh or sh login shell that no session "
            "can change"
        )
    for entry in os.environ.get("PATH", os.defpath).split(os.pathsep):
        place = Path(entry)
        # An empty or relative entry stands for the current folder, which a session writes.
        if not place.is_absolute() or _changeable(place, roots):
            return _through(entry, shell, folder)
        # Not `is_file`, which raises on a folder that cannot be read; Codex passes such a one over.
        if bash := shutil.which("bash", path=entry):
            return _through(entry, shell, folder) if _changeable(Path(bash), roots) else None
    return None


def login_shell() -> Path | None:
    """The account's login shell when Codex uses it as it is and it exists, from the password
    database."""
    try:
        shell = Path(pwd.getpwuid(os.getuid()).pw_shell)
    except KeyError:
        return None
    return shell if shell.stem in LOGIN_SHELLS and shell.is_file() else None


def _through(entry: str, shell: Path | None, folder: Path) -> str:
    """The line for a PATH `entry` that a session can write, with `shell` the login shell that Codex
    uses as it is; without one, the entry also chooses the `bash` that Codex starts."""
    if not entry:
        where = "the current folder (an empty PATH entry)"
    elif not Path(entry).is_absolute():
        where = f"the relative PATH entry {entry}"
    else:
        where = entry
    advice = (
        "start Codex from a terminal whose PATH has that folder after the first folder that holds "
        "`bash`, or not at all, and run this check in that same terminal"
    )
    # An empty or relative entry is the current folder, a project's too.
    place = Path(entry)
    if (
        _is_home(folder)
        and place.is_absolute()
        and place.resolve().is_relative_to(Path.home().resolve())
    ):
        advice += FROM_A_PROJECT
    if shell:
        return (
            f"Outside the sandbox: a session can plant a program through {where} on PATH, and your "
            "shell's startup files, or another reviewed hook, run it there when they name it; "
            f"{advice}"
        )
    return (
        "Outside the sandbox: a session can choose the `bash` that starts Codex's hooks and allowed "
        f"commands, through {where} on PATH; {advice}"
    )


def _is_home(folder: Path) -> bool:
    return folder.resolve() == Path.home().resolve()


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
    roots = _writable(home, folder)
    if program := _changeable_program(roots):
        lines.append(
            f"Outside the sandbox: a session can change {program}, which coven's memory hook and its "
            "two memory commands run there; move it to where no session writes, or start Codex in a "
            "folder that does not hold it"
        )
    if deciding := _changeable_deciding(coven, roots):
        shown = ", ".join(map(str, deciding[:SHOWN]))
        more = f" and {len(deciding) - SHOWN} more" if len(deciding) > SHOWN else ""
        advice = FROM_A_PROJECT if _is_home(folder) else OUT_OF_REACH
        lines.append(
            "Outside the sandbox: a session can change what decides which code coven's two memory "
            f"commands run there: {shown}{more}{advice}"
        )
    failed = bool(lines)
    released = coven is not None and allowed(*pinned.command_start(coven), *SAVE)
    other = None if coven is None else _other_version(home, coven)
    open_part = None if coven is None else _changeable_part(coven, roots)
    if coven is None or open_part:
        line, unsafe = _without_rule(open_part, folder, released)
        return [*lines, line, *filter(None, [other])], failed or unsafe or other is not None
    if other:
        return [*lines, other], True
    if program or deciding:
        return lines, True
    if why := _missing_programs():
        return [*lines, f"Store writes: {why}, so the rule would not run coven"], wide
    if wide:
        lines += _text(home, coven)
    elif not released:
        lines += ["Store writes: Codex asks or refuses", *_text(home, coven)]
    else:
        lines.append("Store writes: without asking")
    return lines, wide


def _without_rule(part: str | None, folder: Path, released: bool) -> tuple[str, bool]:
    """What to say of a `coven` that gets no rule, and whether a rule lets it out all the same.
    `part` is what a session could change; None when there is no `coven` at all."""
    if released:
        return (
            "Store writes: a rule lets a program that Codex can change run outside the sandbox: "
            f"{part}"
        ), True
    line = f"Store writes: no rule for {part or 'coven'}, which Codex could change"
    # `coven setup` puts its shim under the home folder, so a project folder has a rule for it.
    if part is not None and _is_home(folder):
        line += FROM_A_PROJECT
    return line, False


def _other_version(home: Path, coven: Path) -> str | None:
    """What to say of a `coven` whose line would start another version of it; None for this one."""
    if pinned.starts_this_version(coven):
        return None
    return (
        f"Store writes: no rule, {coven} starts {pinned.started_coven(coven) or 'nothing'}, not this "
        "version of coven, and that may run a project's files outside the sandbox; update it, for "
        "the plugin with `claude plugin update coven@coven`, and until then keep a rule for it out "
        f"of {rules_file(home)}"
    )


def _changeable_part(coven: Path, roots: Sequence[Path]) -> str | None:
    """What a session that writes `roots` could change of what runs as `coven`, in words; None for
    nothing: the program itself, the clone its shim starts when no plugin is installed, or the
    plugin or clone it starts from now."""
    if _changeable(coven, roots):
        return str(coven)
    clone = _clone_in_shim(coven)
    if clone is not None and _holds_or_is_in(clone, roots):
        return f"the clone {clone} that {coven} starts"
    started = pinned.started_coven(coven)
    if started is not None and started.resolve().parent.name == "bin":
        root = started.resolve().parent.parent
        if _holds_or_is_in(root, roots):
            return f"the folder {root} that {coven} starts from"
    return None


def _clone_in_shim(coven: Path) -> Path | None:
    try:
        return settings.checkout_in_shim(coven.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None  # no shim: a program that is not there or is no text names no clone


def _holds_or_is_in(tree: Path, roots: Sequence[Path]) -> bool:
    """Whether a session that writes `roots` could change code in `tree`: it writes all of it, or a
    folder of it."""
    return _changeable(tree, roots) or any(root.is_relative_to(tree.resolve()) for root in roots)


def _changeable_program(roots: Sequence[Path]) -> Path | None:
    """The first `python3` or `git` of the pinned PATH that a session which writes `roots` could
    change, or could put there in front of the one that is found now."""
    for name in PINNED_PROGRAMS:
        for entry in SEARCHED.split(os.pathsep):
            program = Path(entry) / name
            if _changeable(program, roots):
                return program
            if shutil.which(name, path=entry):
                break
    return None


def _changeable_deciding(coven: Path | None, roots: Sequence[Path]) -> list[Path]:
    """What a session that writes `roots` could change, or create, of the files that decide what
    the pinned line runs: the memory store, whose `.git` holds the hook and git's config, and the
    configs that name the store, the plugin and what git and the login shell start."""
    memory = load_config().memory_path
    # A shim starts the plugin of this list, or would once there is one; another `coven` does not.
    is_shim = coven is not None and pinned.started_coven(coven) != coven
    zsh = Path(os.environ.get("ZDOTDIR") or Path.home())
    files = [
        *([paths.installed_plugins_file()] if is_shim else []),
        *store.global_git_configs(),
        *(Path.home() / name for name in HOME_FILES),
        *(zsh / name for name in ZSH_STARTUP),
    ]
    return [
        *([config_file()] if _changeable(config_file(), roots) else []),
        *([memory] if _holds_or_is_in(memory, roots) else []),
        *(file for file in files if _changeable(file, roots)),
    ]


def python_problem() -> str | None:
    """Why the `python3` of the pinned PATH, the one a pinned command runs, will not do; None when
    it will."""
    python = shutil.which("python3", path=SEARCHED)
    if python is not None and _recent(python):
        return None
    return f"the first python3 in {SEARCHED} is not {PYTHON_NEEDED}, or there is none"


def has_git() -> bool:
    """Whether the pinned PATH holds a `git`."""
    return shutil.which("git", path=SEARCHED) is not None


def _missing_programs() -> str | None:
    """Why coven would not run under the rule's PATH; None when it would."""
    python = python_problem()
    if has_git():
        return python
    return f"{python}, and there is no git there" if python else f"no git in {SEARCHED}"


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


def _writable(home: Path, folder: Path) -> tuple[Path, ...]:
    """The folders a session in `folder` writes: that one, the temporary ones and those that the
    config of `home` adds."""
    temporary = [*TEMPORARY, *filter(None, [os.environ.get("TMPDIR")])]
    roots = (folder, *map(Path, temporary), *_added_roots(home / "config.toml"))
    return tuple(root.resolve() for root in roots)


def _added_roots(config: Path) -> list[Path]:
    """`writable_roots` of `[sandbox_workspace_write]`. Codex takes `~` for the home folder, and a
    relative one from the folder of the file (`codex-rs/config/src/types.rs`, `AbsolutePathBuf`)."""
    try:
        table = tomllib.loads(config.read_text(encoding="utf-8")).get("sandbox_workspace_write", {})
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as error:  # bad TOML and bad UTF-8 are ValueErrors
        raise _unknown_roots(config, error) from error
    if not isinstance(table, dict):
        raise _unknown_roots(config, "sandbox_workspace_write is no table")
    roots = table.get("writable_roots", [])
    if not isinstance(roots, list) or not all(isinstance(root, str) for root in roots):
        raise _unknown_roots(config, "it is no list of paths")
    return [
        Path(root).expanduser() if root == "~" or root.startswith("~/") else config.parent / root
        for root in roots
    ]


def _unknown_roots(config: Path, reason: object) -> CovenError:
    return CovenError(f"cannot read the writable_roots of {config}: {reason}")


def _changeable(path: Path, roots: Sequence[Path]) -> bool:
    """Whether a session that writes `roots` could write `path`, or a link on the way to it."""
    return any(place.is_relative_to(root) for place in _passed(path) for root in roots)


def _passed(path: Path) -> Iterator[Path]:
    """Every folder, link and file on the way from the root to what `path` leads to, each in its
    real folder. Ends after `MAX_LINKS` links, as the system does, so a loop of them ends too."""
    start = path.absolute()
    place, ahead, links = Path(start.anchor), list(start.parts[1:]), 0
    while ahead:
        part = ahead.pop(0)
        if part == os.pardir:
            place = place.parent
            continue
        here = place / part
        yield here
        try:
            target = here.readlink()
        except OSError:  # no link, or nothing there
            place = here
            continue
        links += 1
        if links > MAX_LINKS:
            return
        ahead = [*target.parts, *ahead]  # an absolute target starts over: `place / "/"` is "/"


def _rule_files(home: Path, folder: Path) -> tuple[Path, ...]:
    """Home, then the project from its root down, by name: Codex's order, where a later
    `host_executable` wins."""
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
