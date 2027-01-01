"""The full check in parts: how the tests are split, what a part records, when the parts join."""

import copy
import dataclasses
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from _pytest.terminal import KNOWN_TYPES
from support import (
    CHECK,
    CHECK_MODULES,
    CORE,
    GOOD,
    REPO,
    TEST_CORE,
    commit_all,
    dump_toml,
    git,
    load_module,
    receipt,
)

CHECK_PARTS = REPO / "standard/check_parts.py"
PLAIN_ID = "tests/test_core.py::test_add"
ACCENT_ID = "tests/test_a.py::test_x[café]"


@pytest.fixture(scope="session")
def check_parts() -> ModuleType:
    return load_module(CHECK_PARTS, "coven_check_parts_under_test", register=True)


@pytest.fixture
def check_env(
    check_env: dict[str, str | None], tmp_path_factory: pytest.TempPathFactory
) -> dict[str, str | None]:
    """The nested pytest runs of a test keep their temporary folders in a folder of their own.

    In the shared one, two runs that clear the same old folder at once get in each other's way:
    pytest warns, and the fixture project makes an error of every warning.
    """
    return {**check_env, "PYTEST_DEBUG_TEMPROOT": str(tmp_path_factory.mktemp("nested"))}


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


# --- what the pytest processes of one run collected ---------------------------------


def note(check_parts: ModuleType, folder: Path, name: str, nodeids: list[str]) -> None:
    collected = check_parts.collected_of(nodeids, check_parts.Split(1, 2))
    (folder / f"{name}.json").write_text(json.dumps(dataclasses.asdict(collected)))


def test_workers_that_collected_the_same_agree(check_parts, tmp_path):
    note(check_parts, tmp_path, "1", ["a", "b", "c"])
    note(check_parts, tmp_path, "2", ["c", "b", "a"])
    assert check_parts.read_collected(tmp_path).total == 3


def test_workers_that_collected_different_tests_are_refused(check_parts, tmp_path):
    note(check_parts, tmp_path, "1", ["a", "b"])
    note(check_parts, tmp_path, "2", ["a", "c"])
    with pytest.raises(ValueError, match="the pytest workers collected different tests"):
        check_parts.read_collected(tmp_path)


def test_a_run_that_noted_nothing_is_refused(check_parts, tmp_path):
    with pytest.raises(ValueError, match="pytest did not say which tests it collected"):
        check_parts.read_collected(tmp_path / "none")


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
        "data_digest": hashlib.sha256(b"").hexdigest(),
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


def test_a_part_that_kept_no_test_of_a_project_needs_no_coverage_data_of_it(check_parts, tmp_path):
    records = {part: record(check_parts, part) for part in (1, 2)}
    for part, data in records.items():
        data["projects"]["tools"] = {
            **data["projects"]["."],
            "total": 1,
            "kept": 2 - part,
            "passed": 2 - part,
            "data": "part-1-1.coverage" if part == 1 else None,
        }
        save(tmp_path, data)
    assert problems(check_parts, tmp_path, (".", "tools")) == []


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


@pytest.mark.parametrize("key", ["total", "digest", "kept", "passed", "data", "data_digest"])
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


# --- check.py part ----------------------------------------------------------------

# Notes the id of each test that runs in the file RAN names.
NOTE_IDS = (
    "import os\n\nimport pytest\n\n\n"
    "@pytest.fixture(autouse=True)\n"
    "def note_id(request):\n"
    '    with open(os.environ["RAN"], "a", encoding="utf-8") as ran:\n'
    '        ran.write(request.node.nodeid + "\\n")\n'
)
MANY = (
    "import pytest\n\n\n"
    '@pytest.mark.parametrize("n", range(8))\n'
    "def test_n(n):\n    assert n >= 0\n"
)
FIELD = re.compile(r"(\w+)=(\S+)")


def fields(out: subprocess.CompletedProcess[str]) -> dict[str, str]:
    return dict(FIELD.findall(receipt(out)))


@pytest.fixture
def many(py_project: Path) -> Path:
    """The green project with nine tests, some in each of two parts."""
    (py_project / "tests/test_many.py").write_text(MANY)
    commit_all(py_project)
    return py_project


def name_in(check_parts: ModuleType, part: int, file: str = "tests/test_core.py") -> str:
    """A test function's name whose id in `file` belongs to `part` of 2."""
    names = (f"test_case_{n}" for n in range(100))
    return next(name for name in names if check_parts.part_of(f"{file}::{name}", 2) == part)


def test_the_parts_run_every_test_once(run_check, many, tmp_path):
    (many / "tests/conftest.py").write_text(NOTE_IDS)
    commit_all(many)
    listed = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=many,
        env={**os.environ, "PYTHONPATH": "src"},
        capture_output=True,
        text=True,
        check=True,
    )
    collected = [line for line in listed.stdout.splitlines() if "::" in line]
    ran = []
    for part in ("1", "2"):
        log = tmp_path / f"ran-{part}"
        run = run_check(
            many, "part", f"{part}/2", "--out", str(tmp_path / part), env={"RAN": str(log)}
        )
        assert run.returncode == 0, run.stdout
        ran += log.read_text().splitlines()
        assert fields(run)["tests"] == str(len(log.read_text().splitlines()))
    assert len(collected) == 9
    assert sorted(ran) == sorted(collected)


def test_the_receipt_of_a_part(run_check, many, tmp_path):
    out = run_check(many, "part", "1/2", "--out", str(tmp_path / "out"))
    sha = git(many, "rev-parse", "--short=7", "HEAD").strip()
    assert re.fullmatch(
        rf"CHECK part exit=0 sha={sha} dirty=no part=1/2 tests=[1-8] of=9 runner=override",
        receipt(out),
    )


def test_a_part_leaves_its_record_and_visible_coverage_data(run_check, many, tmp_path):
    (many / "notes.txt").write_text("")
    run_check(many, "part", "2/2", "--out", str(tmp_path / "out"))
    data = json.loads((tmp_path / "out/part-2.json").read_text())
    assert data["sha"] == git(many, "rev-parse", "HEAD").strip()
    assert (data["dirty"], data["runner"], data["part"], data["parts"]) == (True, "override", 2, 2)
    assert sorted(path.name for path in (tmp_path / "out").iterdir()) == [
        "part-2-0.coverage",
        "part-2.json",
    ]


def test_a_part_runs_nothing_but_tests(run_check, many, tmp_path):
    (many / "src/pkg/core.py").write_text(CORE + "\n\ndef bad(x, y=[]):\n  return y\n")
    out = run_check(many, "part", "1/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 0, out.stdout


def test_a_failing_test_fails_its_part_and_leaves_no_record(run_check, check_parts, many, tmp_path):
    name = name_in(check_parts, 2)
    (many / "tests/test_core.py").write_text(
        TEST_CORE.replace("test_add", name).replace("== 3", "== 4")
    )
    commit_all(many)
    bad = run_check(many, "part", "2/2", "--out", str(tmp_path / "bad"))
    assert bad.returncode == 1
    assert f"FAILED tests/test_core.py::{name}" in bad.stdout
    assert fields(bad)["tests"] == "fail"
    assert list((tmp_path / "bad").iterdir()) == []
    assert run_check(many, "part", "1/2", "--out", str(tmp_path / "good")).returncode == 0


@pytest.mark.parametrize(
    ("mark", "body"),
    [
        ('skip(reason="no")', "pass"),
        ("xfail", "raise ValueError"),
        ("xfail(strict=False)", "pass"),
    ],
    ids=["skipped", "xfailed", "xpassed"],
)
def test_a_part_in_which_no_test_passes_or_fails_ran_none(
    run_check, py_project, check_parts, tmp_path, mark, body
):
    here, other = name_in(check_parts, 1), name_in(check_parts, 2)
    (py_project / "tests/test_core.py").write_text(
        f"import pytest\n\n\n@pytest.mark.{mark}\ndef {here}():\n    {body}\n\n\n"
        f"def {other}():\n    pass\n"
    )
    commit_all(py_project)
    out = run_check(py_project, "part", "1/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 1
    assert "tests: part 1/2 ran no test" in out.stdout
    assert " tests=0 of=2 " in receipt(out)
    assert list((tmp_path / "out").iterdir()) == []


# Each word pytest's summary can count, and what a part with only that word ran: None is a failure.
ONLY = {
    "passed": 2,
    "skipped": 0,
    "xfailed": 0,
    "xpassed": 0,
    "failed": None,
    "error": None,
    # These come next to the word of a test, or say that none ran.
    "deselected": None,
    "warnings": None,
    "subtests passed": None,
    "subtests failed": None,
    "subtests skipped": None,
}


def test_every_word_of_pytests_summary_has_a_meaning_here():
    assert set(KNOWN_TYPES) == set(ONLY)


@pytest.mark.parametrize(("word", "passed"), ONLY.items())
def test_what_a_part_with_one_kind_of_result_ran(check_parts, check_python, word, passed):
    found = check_parts.Collected(total=5, digest="", kept=2)
    assert check_python.part_passed(0, f"2 {word} in 0.01s", found) == passed


def test_a_part_that_kept_tests_and_ran_none_fails(check_parts, check_python, capsys):
    found = check_parts.Collected(total=5, digest="", kept=2)
    assert check_python.part_passed(0, "no tests ran in 0.01s", found) is None
    assert "tests: the part kept 2 tests, but pytest ran none" in capsys.readouterr().out


@pytest.mark.parametrize("code", [0, 5])
def test_a_part_that_kept_no_test_may_run_none(check_parts, check_python, code):
    found = check_parts.Collected(total=5, digest="", kept=0)
    assert check_python.part_passed(code, "no tests ran in 0.01s", found) == 0


def test_a_part_that_keeps_no_test_at_all_fails(run_check, check_parts, py_project, tmp_path):
    (py_project / "tests/test_core.py").write_text(
        TEST_CORE.replace("test_add", name_in(check_parts, 1))
    )
    commit_all(py_project)
    out = run_check(py_project, "part", "2/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 1
    assert "tests: part 2/2 ran no test" in out.stdout
    assert list((tmp_path / "out").iterdir()) == []


def test_a_project_without_tests_fails_its_part(run_check, py_project, tmp_path):
    (py_project / "tests/test_core.py").write_text("")
    commit_all(py_project)
    out = run_check(py_project, "part", "1/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 1
    assert " tests=fail of=0 " in receipt(out)


REPEATS = (
    "import copy\n\n\n"
    "def pytest_collection_modifyitems(items):\n    items.append(copy.copy(items[0]))\n"
)


def test_two_tests_with_one_id_fail_the_part(run_check, check_parts, many, tmp_path):
    (many / "tests/conftest.py").write_text(REPEATS)
    commit_all(many)
    outs = [
        run_check(many, "part", f"{part}/2", "--out", str(tmp_path / str(part))) for part in (1, 2)
    ]
    assert [out.returncode for out in outs] == [1, 1]
    for out in outs:
        assert "tests: two tests have the id 'tests/test_core.py::test_add'" in out.stdout


DESELECTS = "def pytest_collection_modifyitems(items):\n    del items[0]\n"


def test_the_split_comes_after_the_projects_own_choice(run_check, many, tmp_path):
    # A worker loads the project's conftest.py before the plugin, the controller after it.
    (many / "tests/conftest.py").write_text(DESELECTS)
    commit_all(many)
    out = run_check(many, "part", "1/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 0, out.stdout
    assert fields(out)["of"] == "8"


PARTS_RULE = "a part is K/N, with N from 2 and K from 1 to N"


@pytest.mark.parametrize("text", ["0/4", "5/4", "2", "1/1"])
def test_a_bad_part_is_a_setup_error(run_check, py_project, tmp_path, text):
    out = run_check(py_project, "part", text, "--out", str(tmp_path / "out"))
    assert out.returncode == 2
    sha = git(py_project, "rev-parse", "--short=7", "HEAD").strip()
    assert receipt(out) == f'CHECK part exit=2 sha={sha} dirty=no error="{PARTS_RULE}"'


@pytest.mark.parametrize("mode", [["part", "1/2", "--out", "out"], ["full"]], ids=["part", "full"])
def test_an_option_the_mode_does_not_know_is_refused(run_check, py_project, mode):
    out = run_check(py_project, *mode, "--deselect=tests/test_core.py")
    assert out.returncode == 2
    assert "unrecognized arguments: --deselect=tests/test_core.py" in out.stderr
    assert out.stdout == ""


def test_a_folder_that_holds_a_record_is_a_setup_error(run_check, py_project, tmp_path):
    (tmp_path / "part-3.json").write_text("{}")
    out = run_check(py_project, "part", "1/2", "--out", str(tmp_path))
    assert out.returncode == 2
    assert receipt(out).endswith('error="--out holds the record of a part already"')


def test_a_folder_that_cannot_be_made_is_a_setup_error(run_check, py_project, tmp_path):
    (tmp_path / "file").write_text("")
    out = run_check(py_project, "part", "1/2", "--out", str(tmp_path / "file/out"))
    assert out.returncode == 2
    assert receipt(out).endswith('error="--out cannot be made (NotADirectoryError)"')


def test_a_part_needs_a_python_project(run_check, git_repo, tmp_path):
    out = run_check(git_repo, "part", "1/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 2
    assert receipt(out).endswith('error="no Python project found: there are no tests to split"')


def test_a_part_needs_a_commit(run_check, tmp_path):
    repo = tmp_path / "new"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "pyproject.toml").write_text("")
    (repo / "uv.lock").write_text("")
    out = run_check(repo, "part", "1/2", "--out", str(tmp_path / "out"))
    assert out.returncode == 2
    assert receipt(out) == (
        'CHECK part exit=2 sha=none dirty=yes error="a part needs a commit to name in its record"'
    )


def install_standard(repo: Path) -> Path:
    """The repo's `.coven/` as `coven project` installs it, committed; returns its check.py."""
    for name in CHECK_MODULES:
        shutil.copy(REPO / "standard" / name, repo / ".coven" / name)
    for folder, name in (("typescript", "eslint.config.mjs"), ("typescript", "tsconfig.base.json")):
        shutil.copy(REPO / "standard" / folder / name, repo / ".coven" / name)
    commit_all(repo)
    return repo / ".coven/check.py"


def test_without_check_parts_a_part_is_a_setup_error(run_check, py_project, tmp_path):
    check = install_standard(py_project)
    (py_project / ".coven/check_parts.py").unlink()
    out = run_check(py_project, "part", "1/2", "--out", str(tmp_path / "out"), check=check)
    assert out.returncode == 2
    assert "Traceback" not in out.stderr
    assert receipt(out).endswith('error=".coven/check_parts.py is missing (re-run coven project)"')


def test_a_check_parts_from_another_version_is_a_setup_error(run_check, py_project, tmp_path):
    check = install_standard(py_project)
    (py_project / ".coven/check_parts.py").write_text("STANDARD_VERSION = 99\n")
    out = run_check(py_project, "part", "1/2", "--out", str(tmp_path / "out"), check=check)
    assert out.returncode == 2
    assert ".coven/check_parts.py: " in receipt(out)
    assert receipt(out).endswith('re-run coven project"')


# --- check.py full --parts N --from DIR ---------------------------------------------


def sub_tested_in(check_parts: ModuleType, repo: Path, part: int | None) -> None:
    """On a branch, add `sub`; its test, if there is one, is in `part` of 2."""
    git(repo, "checkout", "-q", "-b", "feature")
    core = repo / "src/pkg/core.py"
    core.write_text(CORE + "\n\ndef sub(a: int, b: int) -> int:\n    return a - b\n")
    if part is not None:
        name = name_in(check_parts, part, "tests/test_sub.py")
        (repo / "tests/test_sub.py").write_text(
            f"from pkg.core import sub\n\n\ndef {name}():\n    assert sub(3, 1) == 2\n"
        )
    commit_all(repo)


def run_parts(run_check, repo: Path, folder: Path, check: Path = CHECK) -> None:
    """Both parts of two, each with a folder of its own, as two CI jobs leave them."""
    for part in ("1", "2"):
        out = run_check(repo, "part", f"{part}/2", "--out", str(folder / part), check=check)
        assert out.returncode == 0, out.stdout


def join(run_check, repo: Path, folder: Path, check: Path = CHECK):
    return run_check(
        repo, "full", "--base", "main", "--parts", "2", "--from", str(folder), check=check
    )


@pytest.mark.parametrize("run_options", [{}, {"parallel": True, "patch": ["subprocess"]}])
def test_the_join_gives_the_receipt_of_a_full_check(
    run_check, check_parts, many, tmp_path, run_options
):
    pyproject = copy.deepcopy(GOOD)
    pyproject["tool"]["coverage"]["run"].update(run_options)
    (many / "pyproject.toml").write_text(dump_toml(pyproject))
    sub_tested_in(check_parts, many, 2)
    full = run_check(many, "full", "--base", "main")
    assert full.returncode == 0, full.stdout
    assert " tests=10 coverage=100 " in receipt(full)
    assert receipt(full).endswith(" runner=override")
    run_parts(run_check, many, tmp_path / "out")
    joined = join(run_check, many, tmp_path / "out")
    assert joined.returncode == 0, joined.stdout
    assert receipt(joined) == receipt(full) + " parts=2"


def test_the_join_runs_no_test(run_check, many, tmp_path):
    run_parts(run_check, many, tmp_path / "out")
    (many / "tests/test_core.py").write_text("raise RuntimeError\n")
    out = join(run_check, many, tmp_path / "out")
    assert " tests=9 " in receipt(out)


def test_a_changed_line_no_part_reaches_fails_the_coverage(run_check, check_parts, many, tmp_path):
    sub_tested_in(check_parts, many, None)
    run_parts(run_check, many, tmp_path / "out")
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert " tests=9 coverage=50 " in receipt(out)
    assert receipt(out).endswith(" parts=2")


def test_a_changed_file_no_part_imports_fails_the_coverage(run_check, many, tmp_path):
    git(many, "checkout", "-q", "-b", "feature")
    (many / "src/pkg/new.py").write_text("X: int = 1\nY: int = 2\n")
    commit_all(many)
    run_parts(run_check, many, tmp_path / "out")
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert " coverage=0 " in receipt(out)


def test_a_missing_part_fails_the_check(run_check, many, tmp_path):
    run_parts(run_check, many, tmp_path / "out")
    shutil.rmtree(tmp_path / "out/2")
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert "tests: part 2: missing" in out.stdout.splitlines()
    assert " tests=fail " in receipt(out)
    assert receipt(out).endswith(" parts=2")


def test_a_part_of_another_commit_fails_the_check(run_check, many, tmp_path):
    run_parts(run_check, many, tmp_path / "out")
    old = git(many, "rev-parse", "HEAD").strip()
    git(many, "commit", "-q", "--allow-empty", "-m", "next")
    new = git(many, "rev-parse", "HEAD").strip()
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    for part in (1, 2):
        assert f"tests: part {part}: ran on commit {old}, not {new}" in out.stdout


def test_broken_coverage_data_fails_the_check(run_check, check_parts, many, tmp_path):
    sub_tested_in(check_parts, many, 1)
    run_parts(run_check, many, tmp_path / "out")
    (tmp_path / "out/2/part-2-0.coverage").write_text("not a database")
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert (
        "tests: part 2: the coverage data of project . is not what the part wrote "
        "(part-2-0.coverage)"
    ) in out.stdout.splitlines()
    assert " tests=fail " in receipt(out)


def test_the_join_wants_one_passing_test_of_each_project(run_check, check_parts, many, tmp_path):
    run_parts(run_check, many, tmp_path / "out")
    for part in ("1", "2"):
        file = tmp_path / f"out/{part}/part-{part}.json"
        data = json.loads(file.read_text())
        data["projects"]["."]["passed"] = 0
        data["projects"]["gone"] = {**data["projects"]["."], "passed": 1, "data": None}
        file.write_text(json.dumps(data))
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert "tests: no tests ran (full mode needs at least one passing test)" in out.stdout


@pytest.mark.parametrize(
    ("source", "field"),
    [
        ("\n\ndef bad(items: list[int] = []) -> None:\n    pass\n", "lint"),
        ("\n\ndef untyped(x):\n    return x\n", "types"),
        ("\n\nx=1\n", "format"),
    ],
    ids=["lint", "types", "format"],
)
def test_another_stage_still_fails_the_joined_check(run_check, many, tmp_path, source, field):
    (many / "src/pkg/core.py").write_text(CORE + source)
    commit_all(many)
    run_parts(run_check, many, tmp_path / "out")
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert fields(out)[field] == "fail"
    assert fields(out)["tests"] == "9"


def test_a_settings_problem_still_fails_the_joined_check(run_check, many, tmp_path):
    (many / "mypy.ini").write_text("[mypy]\n")
    commit_all(many)
    run_parts(run_check, many, tmp_path / "out")
    out = join(run_check, many, tmp_path / "out")
    assert out.returncode == 1
    assert fields(out)["settings"] == "fail"
    assert fields(out)["tests"] == "9"


def test_a_project_with_fewer_tests_than_parts_joins(run_check, many, tmp_path):
    service = many / "service"
    shutil.copytree(many / "src", service / "src", ignore=shutil.ignore_patterns("__pycache__"))
    (service / "tests").mkdir()
    (service / "tests/test_core.py").write_text(TEST_CORE)
    (service / "uv.lock").write_text("")
    pyproject = copy.deepcopy(GOOD)
    pyproject["tool"]["ruff"]["extend"] = "../.coven/ruff.toml"
    (service / "pyproject.toml").write_text(dump_toml(pyproject))
    root = copy.deepcopy(GOOD)
    root["tool"]["pytest"]["ini_options"]["testpaths"] = ["tests"]
    (many / "pyproject.toml").write_text(dump_toml(root))
    commit_all(many)
    (service / "src/pkg/core.py").write_text(CORE + "\n\nLIMIT: int = 1\n")
    commit_all(many)
    full = run_check(many, "full", "--base", "HEAD~1")
    assert full.returncode == 0, full.stdout
    assert " projects=2 " in receipt(full)
    run_parts(run_check, many, tmp_path / "out")
    joined = run_check(
        many, "full", "--base", "HEAD~1", "--parts", "2", "--from", str(tmp_path / "out")
    )
    assert joined.returncode == 0, joined.stdout
    assert receipt(joined) == receipt(full) + " parts=2"
    assert fields(joined)["tests"] == "10"


def test_a_dirty_or_overridden_part_shows_in_the_receipt(run_check, many, tmp_path, check):
    run_parts(run_check, many, tmp_path / "out")
    assert " dirty=no " in receipt(join(run_check, many, tmp_path / "out"))
    file = tmp_path / "out/2/part-2.json"
    data = json.loads(file.read_text())
    file.write_text(json.dumps({**data, "dirty": True}))
    assert " dirty=yes " in receipt(join(run_check, many, tmp_path / "out"))


def test_an_overridden_part_shows_in_the_receipt_of_a_check_that_used_uv(
    check, check_parts, tmp_path, monkeypatch
):
    monkeypatch.delenv("COVEN_CHECK_RUNNER", raising=False)
    runners = {}
    for second in ("uv", "override"):
        folder = tmp_path / second
        folder.mkdir()
        save(folder, record(check_parts, 1))
        save(folder, {**record(check_parts, 2), "runner": second})
        runners[second] = check._runner(check_parts.read_joined(folder, SHA, 2, ["."]))
    assert runners == {"uv": "uv", "override": "override"}


def test_an_overridden_part_shows(check_parts, tmp_path):
    for part, runner in ((1, "uv"), (2, "override")):
        save(tmp_path, {**record(check_parts, part), "runner": runner})
    joined = check_parts.read_joined(tmp_path, SHA, 2, ["."])
    assert joined.override() is True
    assert joined.dirty() is False


def test_parts_and_their_join_leave_the_repo_as_it_was(run_check, many, tmp_path):
    check = install_standard(many)
    run_parts(run_check, many, tmp_path / "out", check)
    out = join(run_check, many, tmp_path / "out", check)
    assert out.returncode == 0, out.stdout
    assert git(many, "status", "--porcelain") == ""
    assert not (many / ".coven/__pycache__").exists()


@pytest.mark.parametrize(
    ("options", "error"),
    [
        (["--parts", "2"], "--parts and --from go together"),
        (["--from", "out"], "--parts and --from go together"),
        (["--parts", "1", "--from", "out"], "--parts is a whole number from 2"),
        (["--parts", "x", "--from", "out"], "--parts is a whole number from 2"),
    ],
)
def test_bad_join_options_are_setup_errors(run_check, py_project, options, error):
    out = run_check(py_project, "full", *options)
    assert out.returncode == 2
    sha = git(py_project, "rev-parse", "--short=7", "HEAD").strip()
    assert receipt(out) == f'CHECK full exit=2 sha={sha} dirty=no error="{error}"'


def test_a_join_needs_a_python_project(run_check, git_repo, tmp_path):
    out = run_check(git_repo, "full", "--parts", "2", "--from", str(tmp_path))
    assert out.returncode == 2
    assert receipt(out).endswith('error="no Python project found: there are no tests to split"')


def test_a_measured_file_that_is_gone_does_not_stop_the_join(
    run_check, check_parts, many, tmp_path
):
    # pytest-cov leaves such a file out of a full check's report; the join's report does the same.
    sub_tested_in(check_parts, many, 1)
    (many / "tests/test_gone.py").write_text(
        "import importlib\nfrom pathlib import Path\n\nimport pkg\n\n\n"
        "def test_gone():\n"
        '    file = Path(pkg.__file__).with_name("gone.py")\n'
        '    file.write_text("X = 1\\n")\n'
        "    importlib.invalidate_caches()\n"
        '    importlib.import_module("pkg.gone")\n'
        "    file.unlink()\n"
    )
    commit_all(many)
    full = run_check(many, "full", "--base", "main")
    assert full.returncode == 0, full.stdout
    run_parts(run_check, many, tmp_path / "out")
    joined = join(run_check, many, tmp_path / "out")
    assert receipt(joined) == receipt(full) + " parts=2"
