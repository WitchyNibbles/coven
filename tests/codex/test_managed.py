"""The root-owned copy of coven's Codex guard hook: the command that makes it, and what is checked.

The command runs here without `sudo`, on a folder of the test in the place of `/etc/codex`.
"""

from __future__ import annotations

import copy
import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from support import REPO

from coven.codex import managed
from coven.codex.content import HOOK_FILES
from coven.errors import CovenError

NAMES = [name for name in HOOK_FILES if name.endswith(".py")]
GATE = "codex_tool_gate.py"
REQUIREMENTS = """\
[features]
hooks = true
unified_exec_tty = false
[hooks]
managed_dir = "/etc/codex/coven"
[[hooks.PreToolUse]]
[[hooks.PreToolUse.hooks]]
type = "command"
command = "/usr/bin/env PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -I /etc/codex/coven/codex_tool_gate.py"
timeout = 60
onFailure = "block"
[[hooks.SessionStart]]
[[hooks.SessionStart.hooks]]
type = "command"
command = "/usr/bin/env PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin /usr/bin/python3 -I /etc/codex/coven/codex_session.py"
timeout = 30
"""
EVENTS = ("PreToolUse", "SessionStart")
gnu_tools = pytest.mark.skipif(
    sys.platform != "linux", reason="the install command uses GNU tools (mv -T, sha256sum --quiet)"
)


@pytest.fixture
def package(tmp_path: Path) -> Path:
    """The packaged plugin, in a folder whose name a shell would take apart."""
    folder = tmp_path / 'it\'s a "$HOME" checkout' / "coven"
    shutil.copytree(REPO / "codex/content/plugins/coven", folder)
    return folder


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """What stands for `/etc/codex`. The files are the test's own, so root owns none of them."""
    monkeypatch.setattr(managed, "_others_can_write", lambda _path: False)
    return tmp_path / "etc/codex"


def _here(text: str, root: Path) -> str:
    """`text` for `root` and for the python of the tests, whatever the one of the machine is."""
    return text.replace("/etc/codex", str(root)).replace("/usr/bin/python3", sys.executable)


def _install(
    package: Path, root: Path, *, write_file: bool = True
) -> subprocess.CompletedProcess[str]:
    return _run(managed.install_command(package, write_file=write_file), root)


def _run(command: str, root: Path) -> subprocess.CompletedProcess[str]:
    script = _here(command.removeprefix("sudo "), root)
    return subprocess.run(
        ["/bin/sh", "-c", script],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _reported() -> dict[str, object]:
    """`requirements` as Codex 0.179.0 answered `configRequirements/read` for coven's file."""
    gate = {
        "type": "command",
        "command": managed.COMMAND,
        "commandWindows": None,
        "timeoutSec": 60,
        "async": False,
        "statusMessage": None,
        "onFailure": "block",
        "additionalContextLimit": None,
    }
    start = {
        **gate,
        "command": managed.SESSION_COMMAND,
        "timeoutSec": 30,
        "onFailure": None,
    }
    return {
        "allowManagedHooksOnly": None,
        "featureRequirements": {"hooks": True, "unified_exec_tty": False},
        "hooks": {
            "managedDir": "/etc/codex/coven",
            "PreToolUse": [{"matcher": None, "hooks": [gate]}],
            "SessionStart": [{"matcher": None, "hooks": [start]}],
        },
    }


def _copy_by_hand(package: Path, root: Path) -> Path:
    """What the command leaves, for the checks that must run where it cannot; the real folder."""
    folder = root / "coven-managed-copy.abcdefghij"
    folder.mkdir(parents=True)
    for name in NAMES:
        shutil.copyfile(package / "hooks" / name, folder / name)
    (folder / "__pycache__").mkdir()
    (folder / "__pycache__/prod_guard.cpython-312.pyc").write_bytes(b"")
    (root / "coven").symlink_to(folder)
    (root / "requirements.toml").write_text(managed.REQUIREMENTS)
    return folder


# -- the text ---------------------------------------------------------------------------------------


def test_the_requirements_are_the_text_of_the_plan() -> None:
    assert managed.REQUIREMENTS == REQUIREMENTS


def test_the_command_is_the_text_of_the_plan(package: Path) -> None:
    sums = "".join(
        f"{hashlib.sha256((package / 'hooks' / name).read_bytes()).hexdigest()}  {name}\n"
        for name in NAMES
    )

    assert managed.install_command(package, write_file=True) == (
        "sudo /bin/sh -euc '\n"
        "export PATH=/usr/sbin:/usr/bin:/sbin:/bin\n"
        "umask 022\n"
        "mkdir -p /etc/codex\n"
        "old=$(readlink /etc/codex/coven || true)\n"
        'for d in /etc/codex/coven-managed-copy.??????????; do [ "$d" = "$old" ] || rm -rf "$d"; done\n'
        "new=$(mktemp -d /etc/codex/coven-managed-copy.XXXXXXXXXX)\n"
        "cd $new\n"
        f'for f in {" ".join(NAMES)}; do install -m 644 "$1/hooks/$f" .; done\n'
        "sha256sum --quiet --strict -c <<END\n"
        f"{sums}"
        "END\n"
        "cat >requirements.toml <<END\n"
        f"{REQUIREMENTS}"
        "END\n"
        "/usr/bin/python3 -I -m compileall -q .\n"
        "chmod 755 .\n"
        "file=/etc/codex/requirements.toml\n"
        "if { [ -e $file ] || [ -L $file ]; } && ! cmp -s requirements.toml $file; then\n"
        '  echo "$file holds another text, so nothing was installed. Run coven codex doctor again: '
        "the command it then prints leaves that file alone. Merge this into the file after it. Put "
        "the lines in the tables the file already has: a second [features] table does not parse, and "
        'a file that does not parse stops Codex for every user."\n'
        "  cat requirements.toml\n"
        "  exit 1\n"
        "fi >&2\n"
        "ln -sfn $new /etc/codex/coven-managed-copy.next\n"
        "mv -T /etc/codex/coven-managed-copy.next /etc/codex/coven\n"
        "mv requirements.toml /etc/codex\n"
        f"' sh {shlex.quote(str(package))}"
    )


def test_the_command_can_leave_the_requirements_file_out(package: Path) -> None:
    whole = managed.install_command(package, write_file=True)
    without = managed.install_command(package, write_file=False)

    written = f"cat >requirements.toml <<END\n{REQUIREMENTS}END\n"
    check = whole[whole.index("file=/etc") : whole.index("ln -sfn")]
    kept = whole.replace(written, "").replace(check, "")
    assert without == kept.replace("mv requirements.toml /etc/codex\n", "")
    assert "requirements.toml" not in without


def test_the_script_holds_nothing_its_quotes_or_its_here_documents_would_change(
    package: Path,
) -> None:
    script = managed.install_command(package, write_file=True).split("'")[1]

    assert script.endswith("mv requirements.toml /etc/codex\n")  # no quote ended it before
    assert not set(managed.REQUIREMENTS) & set("$`\\'")


def test_the_file_goes_before_the_folder_when_the_copy_is_removed() -> None:
    assert managed.removal_commands() == [
        "sudo /bin/rm /etc/codex/requirements.toml",
        "sudo /bin/rm -r /etc/codex/coven /etc/codex/coven-managed-copy.*",
    ]


# -- the command, run -------------------------------------------------------------------------------


@gnu_tools
def test_the_command_builds_what_problems_accepts(package: Path, root: Path) -> None:
    folders = []
    for _ in range(3):
        done = _install(package, root)

        assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
        assert managed.problems(_reported(), package, root) == []
        assert (root / "requirements.toml").read_text() == _here(REQUIREMENTS, root)
        folders.append((root / "coven").readlink())

    # The folder an update replaces stays for the calls that read it, until the next update.
    assert len(set(folders)) == 3
    assert {path.name for path in root.iterdir()} == {
        "coven",
        "requirements.toml",
        *(folder.name for folder in folders[1:]),
    }


@gnu_tools
def test_the_copy_is_readable_by_all_and_writable_by_its_owner_alone(
    package: Path, root: Path
) -> None:
    (package / "hooks" / GATE).chmod(0o777)
    assert _install(package, root).returncode == 0

    held = [root, root / "requirements.toml", *(root / "coven").resolve().rglob("*")]
    assert len(held) > 2 * len(NAMES)  # the bytecode too
    assert {path.stat().st_mode & 0o777 for path in held} <= {0o755, 0o644}
    assert (root / "coven").stat().st_mode & 0o777 == 0o755


@gnu_tools
def test_the_command_leaves_another_requirements_file_alone(package: Path, root: Path) -> None:
    root.mkdir(parents=True)
    (root / "requirements.toml").write_text("# theirs\n")

    assert _install(package, root, write_file=False).returncode == 0

    assert (root / "requirements.toml").read_text() == "# theirs\n"
    assert managed.problems(_reported(), package, root) == []


def _published(root: Path) -> list[object]:
    """Which file and which copy Codex would use."""
    status = (root / "requirements.toml").lstat()
    link = root / "coven"
    return [status.st_ino, status.st_mtime_ns, link.readlink() if link.is_symlink() else None]


@gnu_tools
@pytest.mark.parametrize("live", [False, True], ids=["first install", "update"])
@pytest.mark.parametrize(
    "write",
    [
        lambda file: file.write_text("# theirs\n"),
        lambda file: file.write_text(REQUIREMENTS + "[models]\n"),
        lambda file: file.symlink_to("theirs.toml"),
    ],
    ids=["another text", "a merged one", "a dangling link"],
)
def test_a_requirements_file_written_after_doctor_looked_stops_the_command(
    package: Path, root: Path, write: Callable[[Path], object], live: bool
) -> None:
    command = managed.install_command(package, write_file=True)
    file = root / "requirements.toml"
    root.mkdir(parents=True)
    if live:
        assert _run(command, root).returncode == 0
        file.unlink()
    write(file)
    before = _published(root)

    done = _run(command, root)

    assert done.returncode == 1
    assert _published(root) == before
    assert f"{file} holds another text, so nothing was installed" in done.stderr
    assert _here(REQUIREMENTS, root) in done.stderr


@gnu_tools
def test_the_command_removes_only_folders_it_made(package: Path, root: Path) -> None:
    assert _install(package, root).returncode == 0
    theirs = ["coven.backup", "coven.next", "coven-managed-copy.backup"]
    for name in theirs:
        (root / name).mkdir()

    for _ in range(2):
        assert _install(package, root).returncode == 0

    assert [name for name in theirs if not (root / name).is_dir()] == []


@gnu_tools
def test_no_program_of_the_user_s_path_runs_as_root(
    package: Path, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    planted, ran = tmp_path / "planted", tmp_path / "ran"
    planted.mkdir()
    for name in "cat chmod cmp install ln mkdir mktemp mv readlink rm sh sha256sum".split():
        (planted / name).write_text(f"#!/bin/sh\necho {name} >>{shlex.quote(str(ran))}\nexit 1\n")
        (planted / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{planted}{os.pathsep}{os.environ['PATH']}")

    done = _install(package, root)

    assert not ran.exists(), ran.read_text()
    assert done.returncode == 0
    commands = [managed.install_command(package, write_file=True), *managed.removal_commands()]
    assert all(command.startswith("sudo /bin/") for command in commands)


def _change(file: Path) -> None:
    file.write_text("raise SystemExit(0)\n")


def _link_elsewhere(file: Path) -> None:
    file.unlink()
    file.symlink_to(file.with_name("launch.py"))


SPOILED = pytest.mark.parametrize(
    "spoil", [_change, _link_elsewhere, Path.unlink], ids=["changed", "symlink", "missing"]
)


@gnu_tools
@SPOILED
def test_a_package_that_changed_since_doctor_read_it_leaves_the_live_copy(
    package: Path, root: Path, tmp_path: Path, spoil: Callable[[Path], None]
) -> None:
    before = tmp_path / "before"
    shutil.copytree(package, before)
    assert _install(package, root).returncode == 0
    live = (root / "coven").readlink()
    command = managed.install_command(package, write_file=True)
    spoil(package / "hooks" / GATE)

    assert _run(command, root).returncode != 0

    assert (root / "coven").readlink() == live
    assert managed.problems(_reported(), before, root) == []


@gnu_tools
@SPOILED
def test_a_package_that_changed_before_the_first_install_makes_no_copy(
    package: Path, root: Path, spoil: Callable[[Path], None]
) -> None:
    command = managed.install_command(package, write_file=True)
    spoil(package / "hooks" / GATE)

    assert _run(command, root).returncode != 0

    assert not (root / "coven").exists()
    assert not (root / "requirements.toml").exists()  # alone, it would block every call


@gnu_tools
def test_an_extra_file_of_the_package_is_not_copied(package: Path, root: Path) -> None:
    (package / "hooks/extra.py").write_text("")

    assert _install(package, root).returncode == 0

    assert not (root / "coven/extra.py").exists()
    assert managed.problems(_reported(), package, root) == []


# -- what Codex reports -----------------------------------------------------------------------------


def test_a_right_copy_has_no_problems(package: Path, root: Path) -> None:
    _copy_by_hand(package, root)

    assert managed.problems(_reported(), package, root) == []


def test_without_the_file_the_copy_does_nothing(package: Path, root: Path) -> None:
    _copy_by_hand(package, root)

    assert managed.problems(None, package, root) == [f"Codex reads no {root / 'requirements.toml'}"]


@pytest.mark.parametrize("reported", [None, {"hooks": None}], ids=["no file", "other settings"])
@pytest.mark.parametrize("text", [None, "[models]\n"], ids=["no file", "their text"])
def test_a_copy_without_its_text_names_the_missing_step(
    package: Path, root: Path, reported: dict[str, object] | None, text: str | None
) -> None:
    _copy_by_hand(package, root)
    file = root / "requirements.toml"
    file.unlink()
    if text is not None:
        file.write_text(text)

    first, *_ = managed.problems(reported, package, root)

    assert first == f"the copy is there, but nothing starts it yet: add coven's text to {file}"


def _handler(reported: dict[str, object], event: str = "PreToolUse") -> dict[str, object]:
    return reported["hooks"][event][0]["hooks"][0]


@pytest.mark.parametrize(
    ("event", "field", "value"),
    [
        *(
            (event, field, value)
            for event in EVENTS
            for field, value in (
                ("command", "/usr/bin/true"),
                ("command", f"{managed.COMMAND} || true"),
                ("timeoutSec", 600),
                ("timeoutSec", None),
                ("onFailure", "continue"),
                ("async", True),
                ("type", "prompt"),
            )
        ),
        ("PreToolUse", "onFailure", None),
        # A session that its start hook blocks ends without a word.
        ("SessionStart", "onFailure", "block"),
        ("SessionStart", "command", managed.COMMAND),
        ("PreToolUse", "command", managed.SESSION_COMMAND),
    ],
)
def test_another_handler_is_a_problem(
    package: Path, root: Path, event: str, field: str, value: object
) -> None:
    _copy_by_hand(package, root)
    reported = _reported()
    _handler(reported, event)[field] = value

    (problem,) = managed.problems(reported, package, root)

    assert "does not report coven's hook" in problem
    assert f"a {event} hook without a matcher" in problem


def _edited(edit: Callable[[dict[str, object]], object]) -> dict[str, object]:
    reported = copy.deepcopy(_reported())
    edit(reported)
    return reported


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize(
    "edit",
    [
        lambda hooks, event: hooks[event][0].update(matcher="Bash"),
        lambda hooks, event: hooks[event][0].update(matcher=""),
        lambda hooks, event: hooks[event].clear(),
        lambda hooks, event: hooks.pop(event),
        lambda hooks, event: hooks.update({event: "nonsense"}),
    ],
    ids=["matcher", "empty matcher", "no group", "no event", "nonsense"],
)
def test_a_handler_for_some_calls_or_none_is_a_problem(
    package: Path,
    root: Path,
    edit: Callable[[dict[str, object], str], object],
    event: str,
) -> None:
    _copy_by_hand(package, root)

    (problem,) = managed.problems(
        _edited(lambda reported: edit(reported["hooks"], event)), package, root
    )

    assert f"does not report coven's hook from {root / 'requirements.toml'}: a {event}" in problem


def test_a_file_without_hooks_misses_both(package: Path, root: Path) -> None:
    _copy_by_hand(package, root)
    reported = _edited(lambda reported: reported.update(hooks=None))

    problems = managed.problems(reported, package, root)

    assert [event in line for event, line in zip(EVENTS, problems, strict=True)] == [True, True]


@pytest.mark.parametrize("event", EVENTS)
def test_coven_s_hook_beside_another_one_is_enough(package: Path, root: Path, event: str) -> None:
    _copy_by_hand(package, root)
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/bin/true"}]}
    reported = _edited(lambda reported: reported["hooks"][event].insert(0, other))

    assert managed.problems(reported, package, root) == []


@pytest.mark.parametrize(
    ("pins", "missing"),
    [
        ({"hooks": True}, "unified_exec_tty = false"),
        ({"hooks": True, "unified_exec_tty": True}, "unified_exec_tty = false"),
        ({"unified_exec_tty": False}, "hooks = true"),
        ({"hooks": False, "unified_exec_tty": False}, "hooks = true"),
        ({}, "hooks = true, unified_exec_tty = false"),
        (None, "hooks = true, unified_exec_tty = false"),
    ],
)
def test_a_missing_pin_is_a_problem(package: Path, root: Path, pins: object, missing: str) -> None:
    _copy_by_hand(package, root)
    reported = _edited(lambda reported: reported.update(featureRequirements=pins))

    (problem,) = managed.problems(reported, package, root)

    assert problem.endswith(f"[features] does not pin {missing}")


@pytest.mark.parametrize("event", EVENTS)
def test_the_reported_handler_is_the_one_the_file_asks_for(event: str) -> None:
    asked = tomllib.loads(managed.REQUIREMENTS)
    (group,) = asked["hooks"][event]
    (handler,) = group["hooks"]
    reported = _handler(_reported(), event)

    assert set(group) == {"hooks"}
    assert handler.pop("timeout") == reported["timeoutSec"]
    assert handler.get("onFailure") == reported["onFailure"]
    assert handler == {name: reported[name] for name in handler}
    assert asked["features"] == _reported()["featureRequirements"]


def _alone(event: str, **changes: object) -> dict[str, object]:
    """What Codex reports of a file that has the hook of `event` only, with these changes."""

    def edit(reported: dict[str, object]) -> None:
        _handler(reported, event).update(changes)
        for other in set(EVENTS) - {event}:
            reported["hooks"][other].clear()

    return _edited(edit)


def _without_hooks(reported: dict[str, object]) -> None:
    for event in EVENTS:
        reported["hooks"][event].clear()


@pytest.mark.parametrize(
    ("reported", "there"),
    [
        (None, False),
        (_edited(_without_hooks), False),
        (_reported(), True),
        # An older copy, or one that was edited: it is there, and it has problems.
        (_alone("PreToolUse"), True),
        (_alone("SessionStart"), True),
        (_alone("PreToolUse", timeoutSec=1), True),
        (_alone("PreToolUse", command="python3 /etc/codex/coven/old.py"), True),
        (_alone("PreToolUse", command="/usr/bin/true"), False),
    ],
    ids=[
        "no file",
        "no hook",
        "coven's",
        "before the role record",
        "start only",
        "another timeout",
        "another script",
        "theirs",
    ],
)
def test_a_copy_is_there_when_codex_starts_something_from_its_folder(
    reported: dict[str, object] | None, there: bool
) -> None:
    assert managed.is_installed(reported) is there


# -- the files --------------------------------------------------------------------------------------


def test_a_changed_file_is_a_problem(package: Path, root: Path) -> None:
    folder = _copy_by_hand(package, root)
    (folder / GATE).write_bytes((folder / GATE).read_bytes() + b"\n")

    (problem,) = managed.problems(_reported(), package, root)

    assert problem == f"{root / 'coven'} is not this version of coven's: changed {GATE}"


def test_an_older_copy_is_a_problem(package: Path, root: Path) -> None:
    _copy_by_hand(package, root)
    (package / "hooks/prod_guard.py").write_text("# the next release\n")

    (problem,) = managed.problems(_reported(), package, root)

    assert "changed prod_guard.py" in problem


def test_a_missing_file_is_a_problem(package: Path, root: Path) -> None:
    (_copy_by_hand(package, root) / "hooklog.py").unlink()

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.endswith("missing hooklog.py")


def test_a_link_to_the_right_text_is_no_file_of_the_copy(package: Path, root: Path) -> None:
    folder = _copy_by_hand(package, root)
    (folder / GATE).unlink()
    (folder / GATE).symlink_to(package / "hooks" / GATE)

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.endswith(f"changed {GATE}")


@pytest.mark.parametrize("name", ["json.py", "prod_guard", "json.so", "json.pyc"])
def test_an_extra_file_that_python_could_import_is_a_problem(
    package: Path, root: Path, name: str
) -> None:
    folder = _copy_by_hand(package, root)
    if "." in name:
        (folder / name).write_text("")
    else:
        (folder / name).mkdir()  # a package comes before the module of the same name

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.endswith(f"unknown {name}")


def test_the_name_of_an_extra_file_is_printed_on_one_line(package: Path, root: Path) -> None:
    folder = _copy_by_hand(package, root)
    (folder / "a\n\x1b[31mGuarded production: fine.py").write_text("")

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.isprintable()


@pytest.mark.parametrize("name", ["coven", "coven-managed-copy.abcdefghij"])
def test_a_copy_that_is_gone_is_a_problem(package: Path, root: Path, name: str) -> None:
    folder = _copy_by_hand(package, root)
    if name == "coven":
        (root / name).unlink()
    else:
        shutil.rmtree(folder)

    found = managed.problems(_reported(), package, root)

    assert f"{root / 'coven'} cannot be read: No such file or directory" in found


# -- who can write it -------------------------------------------------------------------------------


@pytest.fixture
def python(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An interpreter behind two links, the first of which is `managed.PYTHON`."""
    programs, versions = tmp_path / "usr/bin", tmp_path / "versions"
    programs.mkdir(parents=True)
    versions.mkdir()
    (versions / "python3.12").write_text("")
    (versions / "python3").symlink_to("python3.12")
    (programs / "python3").symlink_to("../../versions/python3")
    monkeypatch.setattr(managed, "PYTHON", programs / "python3")
    return programs / "python3"


OWNED = (
    "etc/codex/requirements.toml",
    "etc/codex/coven",
    "etc/codex/coven-managed-copy.abcdefghij",
    f"etc/codex/coven-managed-copy.abcdefghij/{GATE}",
    "etc/codex/coven-managed-copy.abcdefghij/__pycache__",
    "etc/codex/coven-managed-copy.abcdefghij/__pycache__/prod_guard.cpython-312.pyc",
    "etc/codex",
    "etc",
    ".",
    "usr/bin/python3",
    "usr/bin",
    "versions/python3",
    "versions/python3.12",
    "versions",
)


@pytest.mark.usefixtures("python")
@pytest.mark.parametrize("name", OWNED)
def test_each_file_link_and_folder_on_the_way_must_be_root_s_alone(
    package: Path,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
) -> None:
    _copy_by_hand(package, root)
    open_one = root.parent.parent / name
    monkeypatch.setattr(
        managed,
        "_others_can_write",
        lambda path: Path(os.path.normpath(path)) == open_one,
    )

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.startswith("others than root can write ")
    assert str(open_one.name) in problem


def test_the_program_that_starts_the_interpreter_must_be_root_s_alone(
    package: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_by_hand(package, root)
    monkeypatch.setattr(managed, "_others_can_write", lambda path: path == Path("/usr/bin/env"))

    assert managed.problems(_reported(), package, root) == [
        "others than root can write /usr/bin/env"
    ]


def test_bytecode_that_links_out_of_the_copy_is_followed(
    package: Path, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _copy_by_hand(package, root)
    planted = tmp_path / "planted.pyc"
    planted.write_bytes(b"")
    (folder / "__pycache__/hooklog.cpython-312.pyc").symlink_to(planted)
    monkeypatch.setattr(managed, "_others_can_write", lambda path: path == planted)

    (problem,) = managed.problems(_reported(), package, root)

    assert str(planted) in problem


def test_many_open_files_are_counted_not_listed(
    package: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _copy_by_hand(package, root)
    monkeypatch.setattr(managed, "_others_can_write", lambda path: path.parent == folder)

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.endswith(f" and {len(NAMES) + 1 - 3} more")


def test_the_copy_of_a_user_is_never_accepted(package: Path, tmp_path: Path) -> None:
    """Everything as the command leaves it, but nothing of it is root's: the real owner check."""
    root = tmp_path / "etc/codex"
    _copy_by_hand(package, root)

    found = managed.problems(_reported(), package, root)

    assert any(line.startswith("others than root can write ") for line in found)


class Status:
    def __init__(self, uid: int, mode: int) -> None:
        self.st_uid = uid
        self.st_mode = mode


@pytest.mark.parametrize(
    ("uid", "mode", "open_to_others"),
    [
        (0, 0o100644, False),
        (0, 0o040755, False),
        (0, 0o120777, False),  # a link: its folder decides who can replace it
        (1000, 0o100644, True),
        (1000, 0o120777, True),
        (0, 0o100664, True),
        (0, 0o100646, True),
        (0, 0o041777, True),  # sticky: others can still put something there
    ],
)
def test_only_what_is_root_s_and_closed_to_group_and_others_is_accepted(
    monkeypatch: pytest.MonkeyPatch, uid: int, mode: int, open_to_others: bool
) -> None:
    monkeypatch.setattr(Path, "lstat", lambda _path: Status(uid, mode))

    assert managed._others_can_write(Path("/any")) is open_to_others


def test_a_loop_of_links_is_a_problem_and_ends(
    package: Path, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _copy_by_hand(package, root)
    loop = tmp_path / "loop"
    loop.symlink_to("../" + tmp_path.name + "/loop")
    monkeypatch.setattr(managed, "PYTHON", loop)

    (problem,) = managed.problems(_reported(), package, root)

    assert problem.startswith(f"{loop} cannot be checked: ")


# -- the requirements file and the interpreter ------------------------------------------------------


def _write(text: str) -> Callable[[Path], object]:
    return lambda file: file.write_text(text)


@pytest.mark.parametrize(
    ("make", "other"),
    [
        (lambda _file: None, False),
        (_write(REQUIREMENTS), False),
        (_write("# theirs\n"), True),
        (_write(REQUIREMENTS + "[models]\n"), True),
        (_write(""), True),
        (lambda file: file.write_bytes(b"\xff"), True),
        (lambda file: file.symlink_to("nowhere"), True),
        (Path.mkdir, True),
    ],
    ids=["none", "coven's", "theirs", "both", "empty", "no text", "dangling link", "folder"],
)
def test_a_file_with_another_text_is_the_owner_s_to_merge(
    root: Path, make: Callable[[Path], object], other: bool
) -> None:
    root.mkdir(parents=True)
    make(root / "requirements.toml")

    assert managed.holds_other_text(root) is other


NOT_AS_ROOT = pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")


@pytest.fixture
def closed(package: Path, root: Path) -> Iterator[Path]:
    """A folder with a copy and the file, which only root can enter."""
    _copy_by_hand(package, root)
    root.chmod(0)
    yield root
    root.chmod(0o755)


@NOT_AS_ROOT
def test_a_file_that_cannot_be_looked_at_counts_as_another_text(closed: Path) -> None:
    assert managed.holds_other_text(closed)


@NOT_AS_ROOT
def test_a_closed_folder_is_said_in_words(closed: Path) -> None:
    with pytest.raises(
        CovenError, match=r"cannot be read \(Permission denied\), so coven cannot tell"
    ):
        managed.is_on_disk(closed)


@NOT_AS_ROOT
def test_a_file_that_cannot_be_read_is_the_missing_step(package: Path, root: Path) -> None:
    _copy_by_hand(package, root)
    file = root / "requirements.toml"
    file.chmod(0)

    assert managed.problems(None, package, root) == [
        f"{file} cannot be read by this user (Permission denied): it must be readable by all, since "
        "Codex reads it as the user who starts it"
    ]


@pytest.mark.parametrize(
    ("make", "there"),
    [
        (lambda _root: None, False),
        (lambda root: (root / "coven").symlink_to("gone"), True),
        (lambda root: (root / "requirements.toml").write_text(REQUIREMENTS), True),
        (lambda root: (root / "requirements.toml").write_text("# theirs\n"), False),
    ],
    ids=["nothing", "the link", "coven's text", "another text"],
)
def test_what_is_there_of_the_copy(root: Path, make: Callable[[Path], object], there: bool) -> None:
    assert managed.is_on_disk(root) is False
    root.mkdir(parents=True)
    make(root)

    assert managed.is_on_disk(root) is there


@pytest.mark.parametrize(
    ("script", "good"),
    [("#!/bin/sh\nexit 0\n", True), ("#!/bin/sh\nexit 1\n", False), (None, False)],
    ids=["recent", "old", "none"],
)
def test_the_managed_hook_needs_a_recent_system_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, script: str | None, good: bool
) -> None:
    program = tmp_path / "python3"
    if script is not None:
        program.write_text(script)
        program.chmod(0o755)
    monkeypatch.setattr(managed, "PYTHON", program)

    problem = managed.python_problem()

    assert (problem is None) is good
    assert good or f"{program} is not Python 3.12 or later, or it is missing" in str(problem)
