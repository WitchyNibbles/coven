"""path_walk: where a path leads, walked one component at a time as the kernel walks it. Every folder
here is made up, and the walk only reads links: no test opens or runs what it names."""

import os
import tracemalloc
from pathlib import Path
from types import ModuleType

import pytest
from path_spellings import CURRENT_FOLDER, links
from support import cpu_clock, load_module

SCRIPT = Path(__file__).resolve().parents[2] / "hooks" / "path_walk.py"


@pytest.fixture(scope="module")
def walk() -> ModuleType:
    return load_module(SCRIPT, "path_walk_under_test")


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """The folder a path is read from: not the folder of the process that asks."""
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


def leads(walk: ModuleType, path: str, folder: Path | str) -> set[tuple[str, bool, bool]]:
    """The places of `path` read from `folder`, each as (path, by_process, in_proc)."""
    return {
        (place.path, place.by_process, place.in_proc) for place in walk.places(path, str(folder))
    }


@pytest.mark.parametrize("spelling", CURRENT_FOLDER.values(), ids=CURRENT_FOLDER)
def test_a_spelling_of_the_current_folder_leads_there_by_a_process_link(
    walk: ModuleType, work: Path, spelling: str
) -> None:
    path = spelling.replace("<pid>", str(os.getpid())) + "/x"

    assert leads(walk, path, work) == {(f"{work}/x", True, False)}


def test_a_link_to_the_current_folder_leads_there_by_a_process_link(
    walk: ModuleType, tmp_path: Path, work: Path
) -> None:
    spellings = links(tmp_path)

    found = {name: leads(walk, f"{spelling}/x", work) for name, spelling in spellings.items()}

    assert found == {name: {(f"{work}/x", True, False)} for name in spellings}


@pytest.mark.parametrize(
    "process", ["self", "thread-self", "1", "1234567", "self/task/7", "$$"], ids=str
)
def test_a_process_root_leads_to_the_root_by_a_process_link(
    walk: ModuleType, work: Path, process: str
) -> None:
    assert ("/etc/x", True, False) in leads(walk, f"/proc/{process}/root/etc/x", work)


@pytest.mark.parametrize(("path", "there"), [("/proc/self/cwd", None), ("/proc/self/root", "/")])
def test_a_process_link_is_followed_with_nothing_after_it(
    walk: ModuleType, work: Path, path: str, there: str | None
) -> None:
    assert leads(walk, path, work) == {(there or str(work), True, False)}


@pytest.mark.parametrize("path", ["/dev/fd/3/x", "/proc/self/fd/3/x", "/proc/7/task/8/fd/3/x"])
def test_a_path_through_an_open_file_goes_by_a_process_link_and_ends_in_proc(
    walk: ModuleType, work: Path, path: str
) -> None:
    ((_, by_process, in_proc),) = leads(walk, path, work)

    assert (by_process, in_proc) == (True, True)


@pytest.mark.parametrize("path", ["/dev/fd/3", "/dev/fd/1", "/dev/stdin"])
def test_an_open_file_itself_ends_in_proc(walk: ModuleType, work: Path, path: str) -> None:
    ((_, by_process, in_proc),) = leads(walk, path, work)

    assert (by_process, in_proc) == (False, True)


@pytest.mark.parametrize("path", ["/dev/stdout/", "/dev/stderr/."])
def test_a_stream_with_more_after_it_is_the_open_file(
    walk: ModuleType, work: Path, path: str
) -> None:
    ((_, by_process, in_proc),) = leads(walk, path, work)

    assert (by_process, in_proc) == (True, True)


@pytest.mark.parametrize(
    "path", ["/dev/stdout", "/dev/stderr", "/dev/null", "/dev/tty", "/dev/shm/x", "/tmp/a.txt"]
)
def test_a_stream_or_a_plain_file_has_neither_flag(walk: ModuleType, work: Path, path: str) -> None:
    assert leads(walk, path, work) == {(path, False, False)}


def test_two_slashes_at_the_start_are_one(walk: ModuleType, work: Path) -> None:
    assert leads(walk, "//tmp/a.txt", work) == {("/tmp/a.txt", False, False)}


@pytest.mark.parametrize(
    "path",
    ["/proc", "/proc/self/status", "/proc/cpuinfo", "/proc/self/exe", "/proc/self/fd"],
)
def test_a_file_of_proc_stays_as_written_and_ends_in_proc(
    walk: ModuleType, work: Path, path: str
) -> None:
    # `/proc/self` is the process that opens the path, and `exe` is a link nothing here reads
    assert leads(walk, path, work) == {(path, False, True)}


def test_two_dots_after_a_link_go_to_the_parent_of_its_target(walk: ModuleType, work: Path) -> None:
    (work / "a" / "b" / "c").mkdir(parents=True)
    (work / "to-c").symlink_to("a/b/c")

    assert leads(walk, "to-c/../x", work) == {(f"{work}/a/b/x", False, False)}


def test_a_component_that_is_not_there_stays(walk: ModuleType, work: Path) -> None:
    assert leads(walk, "gone/deeper/x", work) == {(f"{work}/gone/deeper/x", False, False)}


def test_a_dangling_link_leads_to_its_target(walk: ModuleType, tmp_path: Path, work: Path) -> None:
    (work / "dangling").symlink_to(tmp_path / "nowhere" / "file")

    assert leads(walk, "dangling", work) == {(f"{tmp_path}/nowhere/file", False, False)}


def test_the_folder_a_path_is_read_from_is_walked_too(
    walk: ModuleType, tmp_path: Path, work: Path
) -> None:
    (tmp_path / "linked").symlink_to(work)

    assert leads(walk, "x", tmp_path / "linked") == {(f"{work}/x", False, False)}


ORDINARY = [
    "a/b/c",
    "to-c/x",
    "to-absolute/b/../b/c",
    "to-to-c/../..",
    "a/b/back/x",
    "a/b/back/../x",
    "up/work/to-c",
    "missing/x",
    "missing/../to-c/x",
    "to-c/",
    "./a//b/.",
    "dangling",
    "f.txt",
    "to-file",
    "",
]


@pytest.mark.parametrize("path", ORDINARY)
def test_a_path_of_ordinary_folders_leads_where_the_system_says(
    walk: ModuleType, work: Path, path: str
) -> None:
    (work / "a" / "b" / "c").mkdir(parents=True)
    (work / "f.txt").write_text("")
    (work / "to-c").symlink_to("a/b/c")
    (work / "to-absolute").symlink_to(work / "a")
    (work / "to-to-c").symlink_to("to-c")
    (work / "a" / "b" / "back").symlink_to("../../to-c")
    (work / "up").symlink_to("..")
    (work / "dangling").symlink_to("a/nowhere")
    (work / "to-file").symlink_to("f.txt")

    there = os.path.realpath(os.path.join(work, path))

    assert leads(walk, path, work) == {(there, False, False)}


def test_the_target_of_a_link_is_a_name_and_no_pattern(walk: ModuleType, work: Path) -> None:
    (work / "app" / "[id]").mkdir(parents=True)
    (work / "app" / "i").symlink_to(work / "elsewhere")  # what `[id]` would match as a pattern
    (work / "to-id").symlink_to("app/[id]")

    assert leads(walk, "to-id/x", work) == {(f"{work}/app/[id]/x", False, False)}


@pytest.mark.parametrize("name", ["[id]", "i*", "a$b"])
def test_the_folder_a_path_is_read_from_is_a_name_and_no_pattern(
    walk: ModuleType, work: Path, name: str
) -> None:
    (work / name).mkdir()
    (work / "i").symlink_to(work / "elsewhere")
    (work / "a-other").symlink_to(work / "elsewhere")

    assert leads(walk, "x", work / name) == {(f"{work}/{name}/x", False, False)}


PATTERNS = [
    "sho*",
    "short?ut",
    "[s]hortcut",
    "[^x]hortcut",
    "[!x]hortcut",
    "[[:alpha:]]hortcut",
    "shor[![:digit:]]cut",
    "[[=s=]]hortcut",
    "[[.s.]]hortcut",
    "[s$X]hortcut",
    "s[h`cat name`]ortcut",
    "$X",
    "$$",
    "${X}",
    "`cat name`",
    "$(cat name)",
    "short$X",
    "sho${X}",
    "shortcut`true`",
]


@pytest.mark.parametrize("pattern", PATTERNS)
def test_a_pattern_counts_as_a_link_it_can_match_and_stays_as_written(
    walk: ModuleType, tmp_path: Path, work: Path, pattern: str
) -> None:
    (work / "shortcut").symlink_to(tmp_path / "there")

    found = leads(walk, f"{pattern}/x", work)

    assert {(f"{tmp_path}/there/x", False, False), (f"{work}/{pattern}/x", False, False)} <= found


@pytest.mark.parametrize(
    "pattern", ["other*", "[^s]hortcut", "[!s]hortcut", "other$X", "short?"], ids=str
)
def test_a_pattern_leaves_a_link_it_cannot_match(
    walk: ModuleType, work: Path, tmp_path: Path, pattern: str
) -> None:
    (work / "shortcut").symlink_to(tmp_path / "there")

    assert leads(walk, f"{pattern}/x", work) == {(f"{work}/{pattern}/x", False, False)}


THROUGH_SPECIAL_NAMES = [
    "/dev/f?/../cwd",
    "/dev/[^a]d/../cwd",
    "/dev/f[[:alpha:]]/../cwd",
    "/dev/[[:lower:]]d/../cwd",
    "/dev/$X/../cwd",
    "/d*/fd/../cwd",
    "/p$X/self/cwd",
    "/*/self/cwd",
    "/proc/s*/c*",
    "/proc/self/c?d",
    "/proc/t*/../../cwd",
    "/proc/self/t*/1/cwd",
    "/proc/n?t/../cwd",
    "/dev/std*/../../cwd",
]


@pytest.mark.parametrize("spelling", THROUGH_SPECIAL_NAMES)
def test_a_pattern_counts_as_a_special_name_it_can_match(
    walk: ModuleType, work: Path, spelling: str
) -> None:
    assert (f"{work}/x", True, False) in leads(walk, f"{spelling}/x", work)


@pytest.mark.parametrize(
    ("path", "there"),
    [
        ("/proc/s*/status", "/proc/self/status"),
        ("/proc/self/roo?/x", "/x"),
        ("/dev/std*", "/proc/self/fd/0"),
    ],
)
def test_a_pattern_also_leads_to_the_name_it_stands_for(
    walk: ModuleType, work: Path, path: str, there: str
) -> None:
    assert there in {found for found, _, _ in leads(walk, path, work)}


def test_a_chain_of_forty_links_is_followed(walk: ModuleType, work: Path) -> None:
    for step in range(40):
        (work / f"l{step}").symlink_to(f"l{step + 1}")

    assert leads(walk, "l0", work) == {(f"{work}/l40", False, False)}


def test_a_chain_of_more_than_forty_links_is_in_doubt(walk: ModuleType, work: Path) -> None:
    for step in range(41):
        (work / f"l{step}").symlink_to(f"l{step + 1}")

    ((_, by_process, in_proc),) = leads(walk, "l0", work)

    assert (by_process, in_proc) == (True, True)


@pytest.mark.parametrize("target", ["loop", "loop/x", "./loop"])
def test_a_link_that_loops_is_in_doubt(walk: ModuleType, work: Path, target: str) -> None:
    (work / "loop").symlink_to(target)

    found = leads(walk, "loop/x", work)

    assert found
    assert all(by_process and in_proc for _, by_process, in_proc in found)


def test_a_folder_named_by_its_own_link_is_in_doubt(walk: ModuleType) -> None:
    ((_, by_process, in_proc),) = leads(walk, "x", "/proc/self/cwd")

    assert (by_process, in_proc) == (True, True)


def test_a_loop_behind_a_pattern_hides_no_other_place(
    walk: ModuleType, tmp_path: Path, work: Path
) -> None:
    (work / "a-way").symlink_to(tmp_path / "there")
    (work / "z-loop").symlink_to("z-loop")

    found = leads(walk, "*/x", work)

    assert (f"{tmp_path}/there/x", False, False) in found
    assert any(by_process and in_proc for _, by_process, in_proc in found)


def test_links_that_lead_to_the_same_place_are_walked_once(walk: ModuleType, work: Path) -> None:
    for name in "abcd":
        (work / name).symlink_to(".")

    found = leads(walk, "*/" * 8 + "x", work)

    assert (f"{work}/x", False, False) in found
    assert not any(by_process for _, by_process, _ in found)


def test_a_text_with_a_nul_is_no_path(walk: ModuleType, work: Path) -> None:
    assert walk.places("a\0b", str(work)) == frozenset()


# A walk that costs far more than this is stuck in work the limits were meant to stop.
SECONDS = 1.0


@pytest.mark.parametrize(
    "path",
    [
        "/*/../" * 60,
        "*/" * 60,
        "a/" * 50_000,
        "/proc/self/cwd/" * 5_000,
        "/" + "[" * 100_000,
        "/" + "[x]" * 30_000,
    ],
    ids=[
        "globs-at-the-root",
        "globs",
        "a-very-long-path",
        "the-current-folder-over-and-over",
        "open-brackets",
        "sets",
    ],
)
def test_a_costly_word_is_answered_quickly(walk: ModuleType, work: Path, path: str) -> None:
    with cpu_clock() as clock:
        found = walk.places(path, str(work))

    assert found
    assert clock.seconds < SECONDS


def test_a_very_long_path_is_walked_in_little_memory(walk: ModuleType, work: Path) -> None:
    tracemalloc.start()
    try:
        walk.places("b/" * 50_000, str(work))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 50 * 1024 * 1024


def test_a_folder_of_five_thousand_links_is_answered_quickly_and_in_doubt(
    walk: ModuleType, work: Path
) -> None:
    for number in range(5_000):
        (work / f"l{number}").symlink_to(".")

    with cpu_clock() as clock:
        found = leads(walk, "*/" * 60 + "x", work)

    assert any(by_process and in_proc for _, by_process, in_proc in found)
    assert clock.seconds < SECONDS


def test_many_globs_over_a_large_folder_are_answered_quickly(walk: ModuleType, work: Path) -> None:
    for number in range(5_000):
        (work / f"f{number}").write_text("")
    (work / "s").symlink_to(".")
    (work / "t").symlink_to(".")

    with cpu_clock() as clock:
        found = walk.places("*/" * 60 + "x", str(work))

    assert found
    assert clock.seconds < SECONDS
