"""The hook tests see the fixed machine of tests/machine.py, never the folders of the real one."""

import glob
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import corpus_harness as harness
import machine
import pytest
import reaping
from support import REPO

OPEN_FILES = "ls /proc/*/fd"
Processes = Callable[[int], None]


def listed(folder: str | Path) -> set[str]:
    with os.scandir(folder) as entries:
        return {entry.name for entry in entries}


@pytest.mark.parametrize("folder", ["/proc", "/dev", "/usr"])
def test_a_machine_folder_has_the_listing_of_the_table(folder: str) -> None:
    assert listed(folder) == set(machine.FOLDERS[folder])


def test_an_entry_says_what_kind_it_is() -> None:
    with os.scandir("/proc") as entries:
        found = {entry.name: entry for entry in entries}
    assert found["self"].path == "/proc/self"
    assert found["self"].is_symlink()
    assert found["self"].is_dir()
    assert not found["self"].is_dir(follow_symlinks=False)
    assert found["1"].is_dir(follow_symlinks=False)
    assert not found["1"].is_symlink()
    assert not found["cpuinfo"].is_dir()


def test_glob_reads_the_fixed_listing() -> None:
    assert set(glob.glob("/proc/*")) == {f"/proc/{name}" for name in machine.FOLDERS["/proc"]}


def test_a_scratch_folder_is_listed_for_real(tmp_path: Path) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "a.md").touch()
    assert listed(tmp_path / "work") == {"a.md"}


def test_the_checkout_and_pythons_own_folders_are_listed_for_real() -> None:
    assert "path_walk.py" in listed(REPO / "hooks")
    assert "glob.py" in listed(Path(glob.__file__).parent)


def test_the_folders_above_the_scratch_folder_hold_only_the_way_to_it(tmp_path: Path) -> None:
    assert listed(tmp_path.parent) == {tmp_path.name}
    top = tmp_path.parts[1]
    assert listed("/") == {*machine.FOLDERS["/"], top}


def test_a_scratch_link_into_the_machine_leads_to_the_fixed_listing(tmp_path: Path) -> None:
    (tmp_path / "to-proc").symlink_to("/proc")
    assert listed(tmp_path / "to-proc") == set(machine.FOLDERS["/proc"])


@pytest.mark.parametrize("folder", ["/srv/in", "/tmp/.*/x", "/opt/$X"])
def test_a_folder_the_fixed_machine_lacks_is_not_there(folder: str) -> None:
    with pytest.raises(FileNotFoundError):
        os.scandir(folder)


@pytest.mark.parametrize("folder", ["/tmp/a", "/srv/a/b"])
def test_an_empty_folder_of_the_table_has_no_folder_in_it(folder: str) -> None:
    with pytest.raises(FileNotFoundError):
        os.scandir(folder)


def test_a_folder_next_to_the_way_to_the_scratch_folder_is_not_there(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        os.scandir(tmp_path.parent / "another" / "folder")


@pytest.mark.parametrize(
    "folder", ["/usr/lib", "/usr/lib/a", "/proc/self/fd", "/opt", "/home/somebody/work"]
)
def test_a_folder_below_one_that_holds_something_must_be_written_down(folder: str) -> None:
    with pytest.raises(pytest.fail.Exception, match=folder):
        os.scandir(folder)


@pytest.mark.parametrize(
    ("folder", "absent"),
    [
        ("/home/user/scratch/run-0/another", True),
        ("/home/user/scratch/run-0/another/folder", True),
        ("/tmp/a", True),
        ("/home/user/scratch/another", False),
        ("/home/user/work", False),
        ("/home/somebody/work", False),
        ("/home/somebody", False),
        ("/opt", False),
    ],
)
def test_a_scratch_folder_below_home_hides_no_unknown_folder(folder: str, absent: bool) -> None:
    scratch = "/home/user/scratch/run-0/test_x0"
    assert machine._is_below_an_empty_folder(folder, scratch) is absent


def test_an_unknown_folder_fails_the_test_with_an_error_no_hook_swallows() -> None:
    with pytest.raises(
        pytest.fail.Exception, match=r"/opt/unknown.*tests/machine\.py.*tmp_path"
    ) as failed:
        os.scandir("/opt/unknown")
    assert not isinstance(failed.value, Exception)  # so `except Exception` lets it through


def test_a_scratch_link_named_like_a_pattern_does_not_hide_an_unknown_folder(
    tmp_path: Path,
) -> None:
    (tmp_path / "a[b]").symlink_to("/opt")
    with pytest.raises(pytest.fail.Exception, match=r"a\[b\] \(really /opt\)"):
        os.scandir(tmp_path / "a[b]")


def test_an_unknown_folder_fails_the_test_through_a_whole_hook(
    runners: dict[str, harness.Runner], context: harness.Context
) -> None:
    with pytest.raises(pytest.fail.Exception, match="/opt"):
        runners["opencode_server_guard"]("ls /opt/*", context.cwd)


def test_the_reaper_still_sees_the_real_processes() -> None:
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    try:
        assert child.pid in reaping.children()
    finally:
        child.communicate(timeout=30)


@pytest.fixture
def processes(monkeypatch: pytest.MonkeyPatch) -> Processes:
    """Put this many made-up processes on the fixed machine, each with its folder of open files."""

    def put(count: int) -> None:
        names = [str(pid) for pid in range(1, count + 1)]
        open_files = {f"/proc/{name}/fd" for name in names}
        lexists = os.path.lexists
        monkeypatch.setitem(machine.FOLDERS, "/proc", dict.fromkeys(names, machine.Kind.FOLDER))
        monkeypatch.setattr(os.path, "lexists", lambda path: path in open_files or lexists(path))

    return put


def test_a_glob_one_match_below_the_limit_is_allowed(
    runners: dict[str, harness.Runner], context: harness.Context, processes: Processes
) -> None:
    processes(harness.opencode_guard.MAX_GLOB_MATCHES - 1)
    assert runners["opencode_server_guard"](OPEN_FILES, context.cwd).verdict == "allow"


def test_a_glob_with_as_many_matches_as_the_limit_is_refused(
    runners: dict[str, harness.Runner], context: harness.Context, processes: Processes
) -> None:
    processes(harness.opencode_guard.MAX_GLOB_MATCHES)
    said = runners["opencode_server_guard"](OPEN_FILES, context.cwd)
    assert said.verdict == "refuse"
    assert "too many matches" in said.text
