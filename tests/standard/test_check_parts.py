"""The full check in parts: how the tests are split, what a part records, when the parts join."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from support import REPO, load_module

CHECK_PARTS = REPO / "standard/check_parts.py"
PLAIN_ID = "tests/test_core.py::test_add"
ACCENT_ID = "tests/test_a.py::test_x[café]"


@pytest.fixture(scope="session")
def check_parts() -> ModuleType:
    return load_module(CHECK_PARTS, "coven_check_parts_under_test", register=True)


# --- the split --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("nodeid", "parts", "part"),
    [
        (PLAIN_ID, 2, 2),
        (PLAIN_ID, 4, 2),
        (PLAIN_ID, 7, 4),
        (ACCENT_ID, 2, 1),
        (ACCENT_ID, 4, 1),
        (ACCENT_ID, 7, 1),
        ("a", 4, 3),
    ],
)
def test_the_part_of_a_test_is_fixed(check_parts, nodeid, parts, part):
    # Worked out from `sha256sum` of the id, not from the code under test.
    assert check_parts.part_of(nodeid, parts) == part


def test_an_id_that_is_not_valid_unicode_has_a_part(check_parts):
    assert check_parts.part_of("tests/test_a.py::test_x[\udcff]", 4) in range(1, 5)


@pytest.mark.parametrize("seed", ["1", "2"])
def test_the_part_is_the_same_in_another_process(check_parts, seed):
    ids = [f"tests/test_a.py::test_x[{n}]" for n in range(50)]
    code = (
        "import json, runpy, sys\n"
        "part_of = runpy.run_path(sys.argv[1])['part_of']\n"
        "print(json.dumps([part_of(i, 4) for i in json.loads(sys.argv[2])]))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code, str(CHECK_PARTS), json.dumps(ids)],
        env={**os.environ, "PYTHONHASHSEED": seed},
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(out.stdout) == [check_parts.part_of(i, 4) for i in ids]


@pytest.mark.parametrize(
    "text", ["0/4", "5/4", "2", "1/1", "", "a/b", "1/4/4", "-1/4", "01/4", "1/4\n", "¹/4"]
)
def test_a_part_that_is_not_one_of_several_is_refused(check_parts, text):
    assert check_parts.parse_split(text) is None


def test_a_part_is_read_from_its_text(check_parts):
    assert check_parts.parse_split("2/4") == check_parts.Split(2, 4)


# --- the join of the records ------------------------------------------------------

SHA = "a" * 40
# The two parts of one run of one project with three tests.
KEPT = {1: 1, 2: 2}


def record(check_parts: ModuleType, part: int, **changes: object) -> dict:
    """The JSON of a good record of part `part` of 2; `changes` go to its project `.`."""
    project = {
        "total": 3,
        "digest": "d" * 64,
        "kept": KEPT[part],
        "passed": KEPT[part],
        "data": f"part-{part}-0.coverage",
        **changes,
    }
    return {
        "standard": check_parts.STANDARD_VERSION,
        "sha": SHA,
        "dirty": False,
        "runner": "uv",
        "part": part,
        "parts": 2,
        "projects": {".": project},
    }


def save(folder: Path, data: dict, name: str | None = None) -> None:
    """Write the record and the coverage data files it names."""
    (folder / (name or f"part-{data['part']}.json")).write_text(json.dumps(data))
    for project in data["projects"].values():
        if project.get("data"):
            (folder / project["data"]).write_text("")


def problems(
    check_parts: ModuleType, folder: Path, projects: tuple[str, ...] = (".",)
) -> list[str]:
    return check_parts.read_joined(folder, SHA, 2, projects).problems


def test_the_parts_of_one_whole_run_join(check_parts, tmp_path):
    for part in (1, 2):
        save(tmp_path, record(check_parts, part))
    joined = check_parts.read_joined(tmp_path, SHA, 2, ["."])
    assert joined.problems == []
    assert joined.passed(".") == 3
    assert joined.data_files(".") == [tmp_path / f"part-{part}-0.coverage" for part in (1, 2)]


def test_records_in_a_folder_of_their_own_join(check_parts, tmp_path):
    for part in (1, 2):
        (tmp_path / str(part)).mkdir()
        save(tmp_path / str(part), record(check_parts, part))
    assert problems(check_parts, tmp_path) == []


def test_a_missing_part_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    assert problems(check_parts, tmp_path) == ["part 2: missing"]


def test_a_folder_that_is_not_there_misses_every_part(check_parts, tmp_path):
    assert problems(check_parts, tmp_path / "none") == ["part 1: missing", "part 2: missing"]


def test_a_part_twice_is_named(check_parts, tmp_path):
    for part in (1, 2):
        save(tmp_path, record(check_parts, part))
    save(tmp_path, record(check_parts, 2), "other.json")
    assert problems(check_parts, tmp_path) == ["part 2: there 2 times"]


def test_another_commit_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, {**record(check_parts, 2), "sha": "b" * 40})
    assert problems(check_parts, tmp_path) == [f"part 2: ran on commit {'b' * 40}, not {SHA}"]


def test_another_number_of_parts_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, {**record(check_parts, 2), "parts": 3})
    assert problems(check_parts, tmp_path) == ["part 2: one of 3 parts, not of 2"]


def test_a_part_past_the_last_is_named(check_parts, tmp_path):
    for part in (1, 2):
        save(tmp_path, record(check_parts, part))
    save(tmp_path, {**record(check_parts, 2), "part": 3})
    assert problems(check_parts, tmp_path) == ["part 3: there are only 2 parts"]


def test_another_collection_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, record(check_parts, 2, digest="e" * 64))
    assert problems(check_parts, tmp_path) == [
        "part 2: collected different tests from part 1 in project ."
    ]


def test_another_total_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, record(check_parts, 2, total=4))
    assert "part 2: collected 4 tests in project ., part 1 collected 3" in problems(
        check_parts, tmp_path
    )


def test_kept_numbers_that_do_not_add_up_are_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, record(check_parts, 2, kept=1, passed=1))
    assert problems(check_parts, tmp_path) == [
        "parts 1 to 2: kept 2 tests of project ., which has 3"
    ]


def test_a_part_that_kept_no_test_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1, kept=3, passed=3))
    save(tmp_path, record(check_parts, 2, kept=0, passed=0))
    assert problems(check_parts, tmp_path) == ["part 2: ran no test"]


def test_a_missing_coverage_file_is_named(check_parts, tmp_path):
    for part in (1, 2):
        save(tmp_path, record(check_parts, part))
    (tmp_path / "part-2-0.coverage").unlink()
    assert problems(check_parts, tmp_path) == [
        "part 2: the coverage data of project . is missing (part-2-0.coverage)"
    ]


def test_a_part_without_coverage_data_that_another_has_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, record(check_parts, 2, data=None))
    assert problems(check_parts, tmp_path) == ["part 2: has no coverage data of project ."]


def test_a_coverage_file_outside_the_folder_is_refused(check_parts, tmp_path):
    (tmp_path / "parts").mkdir()
    (tmp_path / "stray.coverage").write_text("")
    save(tmp_path / "parts", record(check_parts, 1))
    save(tmp_path / "parts", record(check_parts, 2, data="../stray.coverage"))
    assert problems(check_parts, tmp_path / "parts") == [
        "part 2: the coverage data of project . is missing (../stray.coverage)"
    ]


@pytest.mark.parametrize("text", ["{", "[]", "\udcff"], ids=["cut", "list", "not-utf8"])
def test_a_record_that_is_not_a_json_object_is_named(check_parts, tmp_path, text):
    save(tmp_path, record(check_parts, 1))
    (tmp_path / "part-2.json").write_bytes(text.encode(errors="surrogateescape"))
    assert "part-2.json: not the record of a part" in problems(check_parts, tmp_path)


@pytest.mark.parametrize("key", ["sha", "dirty", "runner", "part", "parts", "projects"])
def test_a_record_without_a_key_is_named(check_parts, tmp_path, key):
    save(tmp_path, record(check_parts, 1))
    data = record(check_parts, 2)
    del data[key]
    (tmp_path / "part-2.json").write_text(json.dumps(data))
    assert f"part-2.json: lacks {key}" in problems(check_parts, tmp_path)


@pytest.mark.parametrize("key", ["total", "digest", "kept", "passed", "data"])
def test_a_project_without_a_key_is_named(check_parts, tmp_path, key):
    save(tmp_path, record(check_parts, 1))
    data = record(check_parts, 2)
    del data["projects"]["."][key]
    (tmp_path / "part-2.json").write_text(json.dumps(data))
    assert f"part-2.json: project . lacks {key}" in problems(check_parts, tmp_path)


def test_a_value_of_another_kind_is_named(check_parts, tmp_path):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, record(check_parts, 2, kept="2"))
    assert "part-2.json: project . has a value of the wrong kind" in problems(check_parts, tmp_path)


@pytest.mark.parametrize("version", [7, None])
def test_the_record_of_another_standard_is_named(check_parts, tmp_path, version):
    save(tmp_path, record(check_parts, 1))
    save(tmp_path, {**record(check_parts, 2), "standard": version})
    assert "part-2.json: from another version of the standard" in problems(check_parts, tmp_path)


def test_a_project_missing_from_one_part_is_named(check_parts, tmp_path):
    first = record(check_parts, 1)
    first["projects"]["tools"] = {**first["projects"]["."], "data": "part-1-1.coverage"}
    save(tmp_path, first)
    save(tmp_path, record(check_parts, 2))
    assert problems(check_parts, tmp_path, (".", "tools")) == [
        "part 2: did not run the tests of project tools"
    ]


def test_a_project_missing_from_every_part_is_named(check_parts, tmp_path):
    for part in (1, 2):
        save(tmp_path, record(check_parts, part))
    assert problems(check_parts, tmp_path, (".", "tools")) == [
        "part 1: did not run the tests of project tools",
        "part 2: did not run the tests of project tools",
    ]
