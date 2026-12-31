"""path_walk: where a path leads, walked one component at a time as the kernel walks it. Every folder
here is made up, and the walk only reads links: no test opens or runs what it names."""

import os
import tracemalloc
from pathlib import Path
from types import ModuleType

import pytest
from path_spellings import CURRENT_FOLDER, links, spellings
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


@pytest.mark.parametrize("name", CURRENT_FOLDER)
def test_a_spelling_of_the_current_folder_leads_there_by_a_process_link(
    walk: ModuleType, tmp_path: Path, work: Path, name: str
) -> None:
    assert leads(walk, f"{spellings(tmp_path)[name]}/x", work) == {(f"{work}/x", True, False)}


def test_a_link_to_the_current_folder_leads_there_by_a_process_link(
    walk: ModuleType, tmp_path: Path, work: Path
) -> None:
    by_name = links(tmp_path)

    found = {name: leads(walk, f"{spelling}/x", work) for name, spelling in by_name.items()}

    assert found == {name: {(f"{work}/x", True, False)} for name in by_name}


@pytest.mark.parametrize("name", ["[to]*", "to-cwd/[id]", "$x", "plain"])
def test_a_named_place_reads_no_pattern_in_the_path(
    walk: ModuleType, tmp_path: Path, work: Path, name: str
) -> None:
    """`t` goes by a process and `to-cwd` is a plain link: a pattern would lead by them, a name does
    not match them."""
    (work / "t").symlink_to("/proc/self/cwd")
    (work / "to-cwd").symlink_to(tmp_path)
    where = tmp_path / "[id]" if name == "to-cwd/[id]" else work / name

    places = walk.named_places(name, str(work))

    assert [(place.path, place.by_process) for place in places] == [(str(where), False)]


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
    ("part", "read"),
    [
        ("[^x]hortcut", "[!x]hortcut"),
        ("[[:digit:]]*.log", "?*.log"),
        ("[^[:space:]x]y", "?y"),
        ("a[[=s=]][[.t.]]b", "a??b"),
        ("x[][:alpha:]]y", "x?y"),
        ("[[:digit:]]$X", "?*"),
        ("ab[$X[:alpha:]]y", "ab*"),
        ("app[...slug]", "app*"),
        ("name", "name"),
    ],
    ids=[
        "a-negated-set",
        "a-class-by-name",
        "a-class-in-a-negated-set",
        "other-named-elements",
        "after-a-closing-bracket",
        "beside-an-expansion",
        "with-an-expansion-inside",
        "no-set-holds-the-class",
        "no-pattern",
    ],
)
def test_a_component_is_read_as_fnmatch_reads_it(walk: ModuleType, part: str, read: str) -> None:
    assert walk.fnmatch_pattern(part) == read


@pytest.mark.parametrize(
    "pattern",
    ["other*", "[^s]hortcut", "[!s]hortcut", "other$X", "short?", "[[:alpha:]]xortcut"],
    ids=str,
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
    "/dev/.*/proc/self/cwd",
    "/dev/.?/proc/self/cwd",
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


@pytest.mark.parametrize("path", ["su*/lnk/x", "*/lnk/x", "s?b/lnk/x", "$X/lnk/x", "s[u]b/l*/x"])
def test_a_pattern_stands_for_a_folder_it_matches_when_more_path_follows(
    walk: ModuleType, work: Path, path: str
) -> None:
    (work / "sub").mkdir()
    (work / "sub" / "lnk").symlink_to("/proc/self/cwd")

    found = leads(walk, path, work)

    assert {(f"{work}/x", True, False), (f"{work}/{path}", False, False)} <= found


@pytest.mark.parametrize(
    ("folders", "path"),
    [("outer/inner", "ou*/in*/lnk/x"), (".hidden", "*/lnk/x")],
    ids=["two-folders", "a-name-that-starts-with-a-dot"],
)
def test_a_link_behind_folders_a_glob_matches_is_followed(
    walk: ModuleType, work: Path, folders: str, path: str
) -> None:
    (work / folders).mkdir(parents=True)
    (work / folders / "lnk").symlink_to("/proc/self/cwd")

    assert (f"{work}/x", True, False) in leads(walk, path, work)


def test_a_glob_with_a_trailing_slash_stands_for_a_folder(walk: ModuleType, work: Path) -> None:
    (work / "sub").mkdir()

    found = leads(walk, "su*/", work)

    assert found == {(f"{work}/sub", False, False), (f"{work}/su*", False, False)}


@pytest.mark.parametrize(("path", "name"), [("su*", "sub"), ("fi*/x", "file")])
def test_a_glob_stands_for_no_folder_at_its_end_and_for_no_file(
    walk: ModuleType, work: Path, path: str, name: str
) -> None:
    (work / "sub").mkdir()
    (work / "file").write_text("")

    assert leads(walk, path, work) == {(f"{work}/{path}", False, False)}, name


def test_a_tree_of_thousands_of_folders_is_walked_to_its_end(walk: ModuleType, work: Path) -> None:
    for outer in range(50):
        for inner in range(60):
            (work / "a" / str(outer) / "b" / str(inner)).mkdir(parents=True)

    with cpu_clock() as clock:
        found = leads(walk, "a/*/b/*/x", work)

    assert (f"{work}/a/49/b/59/x", False, False) in found
    assert not any(by_process for _, by_process, _ in found)
    assert clock.seconds < SECONDS


def test_a_pattern_longer_than_any_name_needs_reads_as_anything(
    walk: ModuleType, tmp_path: Path, work: Path
) -> None:
    (work / "shortcut").symlink_to(tmp_path / "there")

    assert (f"{tmp_path}/there/x", False, False) in leads(walk, "s" + "?" * 2_000 + "/x", work)


def test_a_tree_past_the_budget_is_answered_quickly_and_in_doubt(
    walk: ModuleType, work: Path
) -> None:
    for outer in range(50):
        for inner in range(50):
            (work / str(outer) / str(inner)).mkdir(parents=True)

    with cpu_clock() as clock:
        found = leads(walk, "*/*/" + "a/" * 10 + "x", work)

    assert any(by_process and in_proc for _, by_process, in_proc in found)
    assert clock.seconds < SECONDS


@pytest.mark.parametrize("dots", [".*", ".?", ".[.]", "..*", ".$X", ".${X}", ".[[:punct:]]"])
def test_a_dot_pattern_that_can_match_two_dots_also_climbs(
    walk: ModuleType, work: Path, dots: str
) -> None:
    (work / "a").mkdir()
    (work / "lnk").symlink_to("/proc/self/cwd")

    found = leads(walk, f"a/{dots}/lnk/x", work)

    assert {(f"{work}/x", True, False), (f"{work}/a/{dots}/lnk/x", False, False)} <= found


@pytest.mark.parametrize("dots", ["*", "?*", "[.]*", ".a*", ".??"])
def test_a_pattern_that_cannot_match_two_dots_does_not_climb(
    walk: ModuleType, work: Path, dots: str
) -> None:
    (work / "a").mkdir()
    (work / "lnk").symlink_to("/proc/self/cwd")

    assert leads(walk, f"a/{dots}/lnk/x", work) == {(f"{work}/a/{dots}/lnk/x", False, False)}


def test_a_dot_pattern_climbs_at_the_end_of_a_path_too(walk: ModuleType, work: Path) -> None:
    assert (str(work), False, False) in leads(walk, "a/.*", work)


def test_no_folder_under_proc_is_listed(walk: ModuleType, work: Path) -> None:
    assert leads(walk, "/proc/self/ex?/x", work) == {("/proc/self/ex?/x", False, True)}


@pytest.mark.parametrize("path", ["a\0b", "a\ud800"], ids=["nul", "lone-surrogate"])
def test_a_text_that_cannot_be_a_file_name_is_no_path(
    walk: ModuleType, work: Path, path: str
) -> None:
    assert walk.places(path, str(work)) == frozenset()


@pytest.mark.parametrize("folder", ["/tmp/\0", "/tmp/\ud800"], ids=["nul", "lone-surrogate"])
def test_a_folder_that_cannot_be_a_file_name_is_in_doubt(walk: ModuleType, folder: str) -> None:
    ((_, by_process, in_proc),) = leads(walk, "x", folder)

    assert (by_process, in_proc) == (True, True)


def test_a_name_that_is_not_utf_8_is_walked(walk: ModuleType, work: Path) -> None:
    assert leads(walk, "\udcff/x", work) == {(f"{work}/\udcff/x", False, False)}


LONGEST = 64 * 1024  # a longer word is not walked


@pytest.mark.parametrize(
    "path",
    ["a" * (LONGEST + 1), "é" * 40_000, ("n" * 255 + "/") * 4_000 + "b/../" * 1_000],
    ids=["one-byte-over", "bytes-not-characters", "a-megabyte"],
)
def test_a_long_word_with_no_pattern_is_no_path(walk: ModuleType, work: Path, path: str) -> None:
    with cpu_clock() as clock:
        found = walk.places(path, str(work))

    assert found == frozenset()
    assert clock.seconds < SECONDS


@pytest.mark.parametrize("mark", ["*", "?", "[", "$", "`"])
def test_a_long_word_with_a_pattern_is_in_doubt(walk: ModuleType, work: Path, mark: str) -> None:
    ((_, by_process, in_proc),) = leads(walk, "a/" * (LONGEST // 2) + mark, work)

    assert (by_process, in_proc) == (True, True)


def test_a_word_of_the_longest_length_is_walked(walk: ModuleType, work: Path) -> None:
    assert leads(walk, "a" * LONGEST, work) == {(f"{work}/{'a' * LONGEST}", False, False)}


# Half of this is the aim for any one word; the rest is room for a slower machine.
SECONDS = 1.0
# Long names, then many steps down and up again: each step deals with the whole of what is walked.
LONG_THEN_UP = ("n" * 250 + "/") * 130 + "b/../" * 6_000 + "x"


@pytest.mark.parametrize(
    "path",
    [
        "/*/../" * 60,
        "*/" * 60,
        "*/" * 30_000,
        "a/" * 32_000,
        LONG_THEN_UP,
        "/proc/self/cwd/" * 4_000,
        "/" + "[" * 65_000,
        "/" + "[x]" * 20_000,
        "/" + "*a" * 32_000,
    ],
    ids=[
        "globs-at-the-root",
        "globs",
        "very-many-globs",
        "a-very-long-path",
        "long-then-up",
        "the-current-folder-over-and-over",
        "open-brackets",
        "sets",
        "one-huge-glob",
    ],
)
def test_a_costly_word_is_answered_quickly(walk: ModuleType, work: Path, path: str) -> None:
    with cpu_clock() as clock:
        found = walk.places(path, str(work))

    assert found
    assert clock.seconds < SECONDS


@pytest.mark.parametrize(
    "path",
    ["b/" * 32_000, LONG_THEN_UP, "*/" * 30_000],
    ids=["a-very-long-path", "long-then-up", "very-many-globs"],
)
def test_a_long_word_is_walked_in_little_memory(walk: ModuleType, work: Path, path: str) -> None:
    tracemalloc.start()
    try:
        walk.places(path, str(work))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak < 50 * 1024 * 1024


@pytest.fixture
def crowded(work: Path) -> Path:
    """A folder of five thousand links, each to the folder itself."""
    for number in range(5_000):
        (work / f"l{number}").symlink_to(".")
    return work


def test_globs_over_a_folder_of_links_are_answered_quickly_and_in_doubt(
    walk: ModuleType, crowded: Path
) -> None:
    with cpu_clock() as clock:
        found = leads(walk, "*/" * 60 + "x", crowded)

    assert any(by_process and in_proc for _, by_process, in_proc in found)
    assert clock.seconds < SECONDS


def test_equal_globs_that_match_nothing_are_matched_once(walk: ModuleType, crowded: Path) -> None:
    with cpu_clock() as clock:
        found = leads(walk, "z*/../" * 8_000 + "x", crowded)

    assert found == {(f"{crowded}/x", False, False)}
    assert clock.seconds < SECONDS


def test_differing_globs_that_match_nothing_are_answered_quickly_and_in_doubt(
    walk: ModuleType, crowded: Path
) -> None:
    path = "".join(f"z{number}*/../" for number in range(6_000)) + "x"

    with cpu_clock() as clock:
        found = leads(walk, path, crowded)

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


@pytest.fixture
def many_folders(work: Path) -> Path:
    """A folder of five thousand folders."""
    for number in range(5_000):
        (work / f"d{number}").mkdir()
    return work


# A name no folder can hold, long enough that building a text with it for each folder costs much.
LONG_NAME = "a" * 65_000


@pytest.mark.parametrize(
    "path", ["*/" + LONG_NAME, "*/" + LONG_NAME + "/*"], ids=["behind-a-glob", "between-two-globs"]
)
def test_a_long_name_behind_a_glob_is_answered_quickly_in_little_memory(
    walk: ModuleType, many_folders: Path, path: str
) -> None:
    with cpu_clock() as clock:
        found = leads(walk, path, many_folders)

    tracemalloc.start()
    try:
        walk.places("./" + path, str(many_folders))  # another spelling, so no answer is reused
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert any(by_process and in_proc for _, by_process, in_proc in found)
    assert clock.seconds < SECONDS
    assert peak < 50 * 1024 * 1024


def test_a_long_path_of_ordinary_names_has_its_one_place(walk: ModuleType, work: Path) -> None:
    path = ("n" * 250 + "/") * 260 + "x"  # walked, it builds far more text than a pattern may

    assert leads(walk, path, work) == {(f"{work}/{path}", False, False)}
