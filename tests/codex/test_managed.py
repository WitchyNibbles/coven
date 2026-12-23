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
from collections.abc import Callable
from pathlib import Path

import pytest
from support import REPO

from coven.codex import managed
from coven.codex.content import HOOK_FILES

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
"""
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
    handler = {
        "type": "command",
        "command": managed.COMMAND,
        "commandWindows": None,
        "timeoutSec": 60,
        "async": False,
        "statusMessage": None,
        "onFailure": "block",
        "additionalContextLimit": None,
    }
    return {
        "allowManagedHooksOnly": None,
        "featureRequirements": {"hooks": True, "unified_exec_tty": False},
        "hooks": {
            "managedDir": "/etc/codex/coven",
            "PreToolUse": [{"matcher": None, "hooks": [handler]}],
            "SessionStart": [],
        },
    }


def _copy_by_hand(package: Path, root: Path) -> Path:
    """What the command leaves, for the checks that must run where it cannot; the real folder."""
    folder = root / "coven.abcdef"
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
        "sudo sh -euc '\n"
        "umask 022\n"
        "mkdir -p /etc/codex\n"
        "old=$(readlink /etc/codex/coven || true)\n"
        'for d in /etc/codex/coven.??????; do [ "$d" = "$old" ] || rm -rf "$d"; done\n'
        "new=$(mktemp -d /etc/codex/coven.XXXXXX)\n"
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
        "ln -sfn $new /etc/codex/coven.next\n"
        "mv -T /etc/codex/coven.next /etc/codex/coven\n"
        "mv requirements.toml /etc/codex\n"
        f"' sh {shlex.quote(str(package))}"
    )


def test_the_command_can_leave_the_requirements_file_out(package: Path) -> None:
    whole = managed.install_command(package, write_file=True)
    without = managed.install_command(package, write_file=False)

    written = f"cat >requirements.toml <<END\n{REQUIREMENTS}END\n"
    assert without == whole.replace(written, "").replace("mv requirements.toml /etc/codex\n", "")
    assert "requirements.toml" not in without


def test_the_script_holds_nothing_its_quotes_or_its_here_documents_would_change(
    package: Path,
) -> None:
    script = managed.install_command(package, write_file=True).split("'")[1]

    assert script.endswith("mv requirements.toml /etc/codex\n")  # no quote ended it before
    assert not set(managed.REQUIREMENTS) & set("$`\\'")


def test_the_file_goes_before_the_folder_when_the_copy_is_removed() -> None:
    assert managed.removal_commands() == [
        "sudo rm /etc/codex/requirements.toml",
        "sudo rm -r /etc/codex/coven /etc/codex/coven.*",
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


def _handler(reported: dict[str, object]) -> dict[str, object]:
    return reported["hooks"]["PreToolUse"][0]["hooks"][0]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("command", "/usr/bin/true"),
        ("command", f"{managed.COMMAND} || true"),
        ("timeoutSec", 600),
        ("timeoutSec", None),
        ("onFailure", None),
        ("onFailure", "continue"),
        ("async", True),
        ("type", "prompt"),
    ],
)
def test_another_handler_is_a_problem(package: Path, root: Path, field: str, value: object) -> None:
    _copy_by_hand(package, root)
    reported = _reported()
    _handler(reported)[field] = value

    (problem,) = managed.problems(reported, package, root)

    assert "does not report coven's hook" in problem


def _edited(edit: Callable[[dict[str, object]], object]) -> dict[str, object]:
    reported = copy.deepcopy(_reported())
    edit(reported)
    return reported


@pytest.mark.parametrize(
    "edit",
    [
        lambda reported: reported["hooks"]["PreToolUse"][0].update(matcher="Bash"),
        lambda reported: reported["hooks"]["PreToolUse"][0].update(matcher=""),
        lambda reported: reported["hooks"]["PreToolUse"].clear(),
        lambda reported: reported["hooks"].pop("PreToolUse"),
        lambda reported: reported.update(hooks=None),
        lambda reported: reported["hooks"].update(PreToolUse="nonsense"),
    ],
    ids=["matcher", "empty matcher", "no group", "no event", "no hooks", "nonsense"],
)
def test_a_handler_for_some_calls_or_none_is_a_problem(
    package: Path, root: Path, edit: Callable[[dict[str, object]], object]
) -> None:
    _copy_by_hand(package, root)

    (problem,) = managed.problems(_edited(edit), package, root)

    assert "does not report coven's hook" in problem


def test_coven_s_hook_beside_another_one_is_enough(package: Path, root: Path) -> None:
    _copy_by_hand(package, root)
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "/usr/bin/true"}]}
    reported = _edited(lambda reported: reported["hooks"]["PreToolUse"].insert(0, other))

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


def test_the_reported_handler_is_the_one_the_file_asks_for() -> None:
    asked = tomllib.loads(managed.REQUIREMENTS)
    (group,) = asked["hooks"]["PreToolUse"]
    (handler,) = group["hooks"]
    reported = _handler(_reported())

    assert set(group) == {"hooks"}
    assert handler.pop("timeout") == reported["timeoutSec"]
    assert handler == {name: reported[name] for name in handler}
    assert asked["features"] == _reported()["featureRequirements"]


@pytest.mark.parametrize(
    ("reported", "there"),
    [
        (None, False),
        (_edited(lambda reported: reported["hooks"]["PreToolUse"].clear()), False),
        (_reported(), True),
        # An older copy, or one that was edited: it is there, and it has problems.
        (_edited(lambda reported: _handler(reported).update(timeoutSec=1)), True),
        (
            _edited(
                lambda reported: _handler(reported).update(
                    command="python3 /etc/codex/coven/old.py"
                )
            ),
            True,
        ),
        (_edited(lambda reported: _handler(reported).update(command="/usr/bin/true")), False),
    ],
    ids=["no file", "no hook", "coven's", "another timeout", "another script", "theirs"],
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


@pytest.mark.parametrize("name", ["coven", "coven.abcdef"])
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
    "etc/codex/coven.abcdef",
    f"etc/codex/coven.abcdef/{GATE}",
    "etc/codex/coven.abcdef/__pycache__",
    "etc/codex/coven.abcdef/__pycache__/prod_guard.cpython-312.pyc",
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
