"""The root-owned copy of coven's Codex guard hook, which `/etc/codex/requirements.toml` makes
mandatory.

A flag, a project's config or a missing review switches the plugin's hook off; nothing short of root
does that to this one. coven prints the commands that make and remove the copy and never runs them:
it only checks what is there.
"""

from __future__ import annotations

import hashlib
import shlex
import stat
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Final

from coven.codex import runner
from coven.codex.content import HOOK_FILES
from coven.codex.pinned import PINNED_PATH
from coven.doctor import PYTHON_MINIMUM
from coven.errors import CovenError
from coven.proc import run_reaped
from coven.text import one_line

ROOT: Final = Path("/etc/codex")
FILE: Final = "requirements.toml"
COPY: Final = "coven"  # a link to the folder that holds the copy
ENV: Final = Path("/usr/bin/env")
PYTHON: Final = Path("/usr/bin/python3")
_START: Final = f"/usr/bin/env PATH={PINNED_PATH} /usr/bin/python3 -I /etc/codex/coven"
COMMAND: Final = f"{_START}/codex_tool_gate.py"
TIMEOUT: Final = 60
# Without it a session of somebody who has no coven plugin has no role on record, and the guard
# gives it a project manager's limits.
SESSION_COMMAND: Final = f"{_START}/codex_session.py"
SESSION_TIMEOUT: Final = 30
REQUIREMENTS: Final = f"""\
[features]
hooks = true
unified_exec_tty = false
[hooks]
managed_dir = "/etc/codex/coven"
[[hooks.PreToolUse]]
[[hooks.PreToolUse.hooks]]
type = "command"
command = "{COMMAND}"
timeout = {TIMEOUT}
onFailure = "block"
[[hooks.SessionStart]]
[[hooks.SessionStart.hooks]]
type = "command"
command = "{SESSION_COMMAND}"
timeout = {SESSION_TIMEOUT}
"""
# The handler of each event, as `configRequirements/read` of Codex 0.179.0 reports it.
HANDLERS: Final[Mapping[str, Mapping[str, object]]] = {
    "PreToolUse": {
        "type": "command",
        "command": COMMAND,
        "timeoutSec": TIMEOUT,
        "onFailure": "block",
        "async": False,
    },
    "SessionStart": {
        "type": "command",
        "command": SESSION_COMMAND,
        "timeoutSec": SESSION_TIMEOUT,
        "onFailure": None,  # a session that its start hook blocks ends without a message
        "async": False,
    },
}
# For a person who merges the text; the script prints it too, inside its quotes.
MERGE_ADVICE: Final = (
    "Put the lines in the tables the file already has: a second [features] table does not parse, "
    "and a file that does not parse stops Codex for every user."
)
PINS: Final[Mapping[str, bool]] = {"hooks": True, "unified_exec_tty": False}
NAMES: Final = tuple(name for name in HOOK_FILES if name.endswith(".py"))
BYTECODE: Final = "__pycache__"
SHOWN: Final = 3  # the names one line of doctor gives


def python_problem() -> str | None:
    """Why the interpreter of the managed hook will not do; None when it will. The hook would then
    refuse every call of every user."""
    check = f"import sys; raise SystemExit(sys.version_info < {PYTHON_MINIMUM})"
    try:
        done = run_reaped([str(PYTHON), "-I", "-c", check], timeout=runner.TIMEOUT)
        recent = done.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        recent = False
    if recent:
        return None
    needed = "{}.{}".format(*PYTHON_MINIMUM)
    return (
        f"{PYTHON} is not Python {needed} or later, or it is missing: with it the managed guard "
        "hook would refuse every call of every user"
    )


# -- the commands coven prints ----------------------------------------------------------------------


def install_command(package: Path, *, write_file: bool) -> str:
    """What a person runs as root to install the copy, or to update it. It holds the hashes of
    `package`, so a file that changes before it runs stops it, with the live copy untouched.

    Without `write_file` it leaves `requirements.toml`, which holds another text, alone. With it the
    script looks again, as root: the file can be new, or one that doctor could not see."""
    sums = "".join(
        f"{hashlib.sha256((package / 'hooks' / name).read_bytes()).hexdigest()}  {name}\n"
        for name in NAMES
    )
    write = f"cat >{FILE} <<END\n{REQUIREMENTS}END\n" if write_file else ""
    check = f"""\
file=/etc/codex/{FILE}
if {{ [ -e $file ] || [ -L $file ]; }} && ! cmp -s {FILE} $file; then
  echo "$file holds another text, so nothing was installed. Run coven codex doctor again: \
the command it then prints leaves that file alone. Merge this into the file after it. {MERGE_ADVICE}"
  cat {FILE}
  exit 1
fi >&2
"""
    # Last: without the folder, the file blocks every call.
    publish = f"mv {FILE} /etc/codex\n" if write_file else ""
    return f"""\
sudo /bin/sh -euc '
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 022
mkdir -p /etc/codex
old=$(readlink /etc/codex/coven || true)
for d in /etc/codex/coven-managed-copy.??????????; do [ "$d" = "$old" ] || rm -rf "$d"; done
new=$(mktemp -d /etc/codex/coven-managed-copy.XXXXXXXXXX)
cd $new
for f in {" ".join(NAMES)}; do install -m 644 "$1/hooks/$f" .; done
sha256sum --quiet --strict -c <<END
{sums}END
{write}/usr/bin/python3 -I -m compileall -q .
chmod 755 .
{check if write_file else ""}ln -sfn $new /etc/codex/coven-managed-copy.next
mv -T /etc/codex/coven-managed-copy.next /etc/codex/coven
{publish}' sh {shlex.quote(str(package))}"""


def removal_commands() -> list[str]:
    """In this order: without the folder, the file blocks every call."""
    return [
        "sudo /bin/rm /etc/codex/requirements.toml",
        "sudo /bin/rm -r /etc/codex/coven /etc/codex/coven-managed-copy.*",
    ]


def is_on_disk(root: Path = ROOT) -> bool:
    """Whether there is something of the copy, whatever Codex makes of it."""
    try:
        return _is_there(root / COPY) or (_is_there(root / FILE) and not holds_other_text(root))
    except OSError as error:
        raise CovenError(
            f"{root} cannot be read ({error.strerror}), so coven cannot tell whether the managed "
            "guard hook is there"
        ) from error


def holds_other_text(root: Path = ROOT) -> bool:
    """Whether the requirements file is there with a text that is not coven's alone, or cannot be
    looked at: then it is the owner's to change."""
    file = root / FILE
    try:
        return _is_there(file) and file.read_bytes() != REQUIREMENTS.encode()
    except OSError:
        return True


def unreadable_file(root: Path = ROOT) -> str | None:
    """Why this user cannot read the requirements file; None when it can, or when there is none."""
    file = root / FILE
    try:
        file.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        return (
            f"{file} cannot be read by this user ({error.strerror}): it must be readable by all, "
            "since Codex reads it as the user who starts it"
        )
    return None


def _is_there(path: Path) -> bool:
    """Raises when it cannot tell; `exists` and `lexists` would say no, or say it of a link."""
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


# -- what is there ----------------------------------------------------------------------------------


def is_installed(requirements: Mapping[str, object] | None) -> bool:
    """Whether Codex starts a hook from the folder of the copy: coven's, an older or a changed
    one."""
    return requirements is not None and any(
        "/etc/codex/coven/" in str(handler.get("command"))
        for event in HANDLERS
        for group in _groups(requirements, event)
        for handler in _records(group.get("hooks"))
    )


def problems(
    requirements: Mapping[str, object] | None, package: Path, root: Path = ROOT
) -> list[str]:
    """Why the managed hook does not do, for every session, what the plugin's hook of `package` does,
    one line per reason. `requirements` is what Codex reports of the file."""
    file = root / FILE
    step = None if is_installed(requirements) else _missing_step(root)
    if requirements is None:
        return [step or f"Codex reads no {file}"]
    reported = reported_problems(requirements, file)
    files = (_copy_problem(package, root / COPY), _owner_problem(root))
    return [*filter(None, [step]), *reported, *filter(None, files)]


def reported_problems(requirements: Mapping[str, object], file: Path = ROOT / FILE) -> list[str]:
    """How what Codex reports of `file` differs from what coven's text asks for."""
    handlers = (_handler_problem(requirements, event, file) for event in HANDLERS)
    return list(filter(None, [*handlers, _pin_problem(requirements, file)]))


def _missing_step(root: Path) -> str | None:
    """What is left to do between the install command and a hook that runs, when the text is to be
    merged by hand."""
    if unreadable := unreadable_file(root):
        return unreadable
    file = root / FILE
    if file.exists() and COMMAND.encode() in file.read_bytes():
        return None
    return f"the copy is there, but nothing starts it yet: add coven's text to {file}"


def _records(raw: object) -> list[dict[str, object]]:
    return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []


def _groups(requirements: Mapping[str, object], event: str) -> list[dict[str, object]]:
    hooks = requirements.get("hooks")
    return _records(hooks.get(event)) if isinstance(hooks, dict) else []


def _handler_problem(requirements: Mapping[str, object], event: str, file: Path) -> str | None:
    wanted = HANDLERS[event]
    for group in _groups(requirements, event):
        for handler in _records(group.get("hooks")):
            reported = {name: handler.get(name) for name in wanted}
            if group.get("matcher") is None and reported == wanted:
                return None
    return (
        f"Codex does not report coven's hook from {file}: a {event} hook without a "
        f"matcher, with coven's command and timeout, {_on_failure(wanted)}"
    )


def _on_failure(handler: Mapping[str, object]) -> str:
    value = handler["onFailure"]
    return "without onFailure" if value is None else f'with onFailure = "{value}"'


def _pin_problem(requirements: Mapping[str, object], file: Path) -> str | None:
    reported = requirements.get("featureRequirements")
    pinned = reported if isinstance(reported, dict) else {}
    missing = [
        f"{name} = {str(value).lower()}"
        for name, value in PINS.items()
        if pinned.get(name) is not value
    ]
    if not missing:
        return None
    return f"{file}: [features] does not pin {', '.join(missing)}"


def _copy_problem(package: Path, copy: Path) -> str | None:
    """How the files of the copy differ from those of `package`. Whatever else lies there counts,
    since python could import it in the place of a module; not its own bytecode."""
    try:
        held = {path.name for path in copy.iterdir()} - {BYTECODE}
        changed = [
            name
            for name in NAMES
            if name in held and not _same_file(copy / name, package / "hooks" / name)
        ]
    except OSError as error:
        return f"{copy} cannot be read: {error.strerror}"
    differences = (
        ("missing", sorted(set(NAMES) - held)),
        ("changed", changed),
        ("unknown", sorted(held - set(NAMES))),
    )
    said = [f"{what} {_shown(names)}" for what, names in differences if names]
    return f"{copy} is not this version of coven's: {'; '.join(said)}" if said else None


def _same_file(path: Path, shipped: Path) -> bool:
    regular = path.is_file() and not path.is_symlink()
    return regular and path.read_bytes() == shipped.read_bytes()


def _shown(names: Sequence[str]) -> str:
    shown = ", ".join(one_line(name) for name in names[:SHOWN])
    return f"{shown} and {len(names) - SHOWN} more" if len(names) > SHOWN else shown


# -- who can write it -------------------------------------------------------------------------------


def _owner_problem(root: Path) -> str | None:
    """Which of the files that decide what the hook does, or of the links and folders on the way to
    them, somebody other than root can write."""
    try:
        copy = (root / COPY).resolve()
        ends = [root / FILE, root / COPY, *copy.rglob("*"), PYTHON, ENV]
        passed = dict.fromkeys(place for end in ends for place in _passed(end))
        loose = [str(place) for place in passed if _others_can_write(place)]
    except OSError as error:
        return f"{one_line(str(error.filename))} cannot be checked: {error.strerror}"
    return f"others than root can write {_shown(loose)}" if loose else None


def _passed(path: Path) -> Iterator[Path]:
    """`path`, what it leads to, and every folder and link on the way there."""
    path.stat()  # raises for a loop of links, which would never end below
    ahead, seen = [path], set[Path]()
    while ahead:
        place = ahead.pop()
        if place in seen:
            continue
        seen.add(place)
        yield place
        ahead.append(place.parent)
        if place.is_symlink():
            ahead.append(place.parent / place.readlink())


def _others_can_write(path: Path) -> bool:
    """The mode's group bits also show an access list that lets somebody write. A link has no mode
    of its own: its folder decides who replaces it."""
    status = path.lstat()
    closed = stat.S_ISLNK(status.st_mode) or not status.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    return status.st_uid != 0 or not closed
