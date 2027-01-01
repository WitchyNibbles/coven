"""The store: what counts once, what the summary says, and who may read the file."""

import itertools
import json
import os
import sqlite3
import stat
from collections.abc import Iterator, Mapping
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from coven.improve import store as store_module
from coven.improve.events import OPS
from coven.improve.store import Added, Store, StoreError, Summary

SAMPLE = Path(__file__).with_name("events.jsonl")
EXPECTED = json.loads(Path(__file__).with_name("expected-summary.json").read_text(encoding="utf-8"))
NOW = datetime(2027, 1, 1, 12, tzinfo=UTC)
PRIVATE = ("tok-0123456789abcdef", "/srv/private/plan.txt", "please call me back")
DATASET = "sample"
FILE = "events.jsonl"


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "cache" / "improve" / "events.sqlite3"


def line(ident: str = "e1", **changes: object) -> str:
    """A refusal in the form, with `changes` in it."""
    given: dict[str, object] = {
        "v": 1,
        "id": ident,
        "project": "p1",
        "session": "s1",
        "task": "t1",
        "engine": "fixture",
        "revision": "control",
        "kind": "guard",
        "op": "prod_guard",
        "result": "refuse",
        "duration_ms": 20,
        "label": None,
    }
    return json.dumps({**given, **changes}) + "\n"


def sample_lines() -> list[str]:
    return SAMPLE.read_text(encoding="utf-8").splitlines(keepends=True)


def add(path: Path, *lines: str, dataset: str = DATASET, file: str = FILE) -> Added:
    with Store.open(path, create=True) as store:
        return store.add(dataset, file, lines, NOW)


def summary(path: Path) -> Summary:
    with Store.open(path, create=False) as store:
        return store.summary()


def expected_part(got: object, expected: object) -> object:
    """`got` without the keys that the expected file does not have, at every depth."""
    if isinstance(got, dict) and isinstance(expected, dict):
        return {key: expected_part(got.get(key), value) for key, value in expected.items()}
    return got


def sample_part(path: Path) -> object:
    return expected_part(asdict(summary(path)), EXPECTED)


def stored_bytes(path: Path) -> bytes:
    return b"".join(each.read_bytes() for each in path.parent.iterdir())


# What a file holds, and how often it is read.


def test_the_sample_gives_its_expected_numbers_each_time_it_is_read(path: Path) -> None:
    add(path, *sample_lines())
    assert sample_part(path) == EXPECTED
    add(path, *sample_lines())
    assert sample_part(path) == EXPECTED


def test_a_rotated_file_counts_each_event_once(path: Path) -> None:
    add(path, *sample_lines())
    add(path, *sample_lines(), file="events.jsonl.1")
    add(path, line("e16"), line("e17"))
    found = summary(path)
    assert (found.input_rows, found.unique_events, found.duplicates) == (18, 17, 1)


def test_a_file_rotated_before_its_last_line_loses_and_doubles_nothing(path: Path) -> None:
    *head, last = sample_lines()
    add(path, *head, last)
    add(path, *head, file="events.jsonl.1")
    add(path, last)
    assert sample_part(path) == EXPECTED


def test_a_replaced_file_keeps_the_old_events_and_adds_the_new_ones(path: Path) -> None:
    add(path, line("e1"), line("e2"), line("e3"))
    add(path, line("e1"), line("e4"))
    found = summary(path)
    assert (found.input_rows, found.unique_events, found.duplicates) == (2, 4, 0)


def test_a_cut_last_line_is_left_out_until_it_is_whole(path: Path) -> None:
    whole = line("e2")
    assert add(path, line("e1"), whole[:-20]).cut_lines == 1
    found = summary(path)
    counts = (found.input_rows, found.unique_events, found.cut_lines, found.invalid_rows)
    assert counts == (1, 1, 1, 0)
    add(path, line("e1"), whole.rstrip("\n"))
    assert summary(path).unique_events == 1  # the next byte might still change it
    add(path, line("e1"), whole)
    found = summary(path)
    assert (found.input_rows, found.unique_events, found.cut_lines) == (2, 2, 0)


def test_an_import_stopped_in_the_middle_leaves_nothing(path: Path) -> None:
    add(path, line("e1"))

    def stops() -> Iterator[str]:
        yield from (line("e2"), "no event\n", line("e1", result="allow"))
        raise KeyboardInterrupt

    before = summary(path)
    with pytest.raises(KeyboardInterrupt), Store.open(path, create=True) as store:
        store.add(DATASET, FILE, stops(), NOW)
    assert summary(path) == before
    add(path, line("e1"), line("e2"))
    assert summary(path).unique_events == 2


def test_invalid_lines_and_dropped_fields_are_replaced_with_the_file(path: Path) -> None:
    lines = (line("e1", note="x", cwd="y"), "no event\n", "\n", line("e2", result="maybe"))
    for _ in range(2):
        added = add(path, *lines)
        found = summary(path)
        assert (found.input_rows, found.invalid_rows, found.dropped_fields) == (4, 3, 2)
    assert [(each.line, each.field) for each in added.problems] == [
        (2, "json"),
        (3, "json"),
        (4, "result"),
    ]
    add(path, line("e1"))
    found = summary(path)
    assert (found.input_rows, found.invalid_rows, found.dropped_fields) == (1, 0, 0)


def test_only_the_first_problems_are_kept(path: Path) -> None:
    added = add(path, *["no event\n"] * 1000)
    assert added.invalid_rows == 1000
    assert len(added.problems) == store_module.MAX_PROBLEMS


def test_a_file_without_a_valid_line_gives_zero_events(path: Path) -> None:
    assert add(path).new_events == 0
    found = summary(path)
    assert (found.input_rows, found.unique_events, found.projects) == (0, 0, {})


# Two events with the same id, in both orders.

UNKNOWN = {"result": "unknown", "duration_ms": None}


def both_orders(path: Path, first: str, second: str, *, one_file: bool) -> Summary:
    if one_file:
        add(path, first, second)
    else:
        add(path, first, file="a")
        add(path, second, file="b")
    return summary(path)


def counted(found: Summary) -> tuple[int, int, int, int]:
    return found.unique_events, found.duplicates, found.copies, found.conflicts


@pytest.mark.parametrize("one_file", [True, False], ids=["one file", "two files"])
class TestEqualIds:
    def test_an_equal_event_is_a_duplicate(self, path: Path, one_file: bool) -> None:
        assert counted(both_orders(path, line(), line(), one_file=one_file)) == (1, 1, 0, 0)

    @pytest.mark.parametrize("known_first", [True, False])
    def test_the_known_result_stays(self, path: Path, one_file: bool, known_first: bool) -> None:
        known = line(kind="script", op="git", result="ok", duration_ms=70)
        unknown = line(kind="script", op="git", **UNKNOWN)
        pair = (known, unknown) if known_first else (unknown, known)
        found = both_orders(path, *pair, one_file=one_file)
        assert counted(found) == (1, 1, 0, 0)
        assert found.script["git"].total_ms == 70
        assert found.completeness.unknown_result == 0

    @pytest.mark.parametrize("name", ["project", "session", "task"])
    @pytest.mark.parametrize("swapped", [True, False])
    def test_another_place_is_a_copy(
        self, path: Path, one_file: bool, name: str, swapped: bool
    ) -> None:
        pair = [line(), line(**{name: "other"})]
        found = both_orders(path, *(reversed(pair) if swapped else pair), one_file=one_file)
        assert counted(found) == (1, 0, 1, 0)

    @pytest.mark.parametrize("name", ["project", "session", "task"])
    @pytest.mark.parametrize("known_first", [True, False])
    @pytest.mark.parametrize("known_is_moved", [True, False])
    def test_a_copy_gives_and_takes_the_known_result(
        self, path: Path, one_file: bool, name: str, known_first: bool, known_is_moved: bool
    ) -> None:
        moved, unmoved = {name: "other"}, dict[str, object]()
        known = {"kind": "script", "op": "git", "result": "ok", "duration_ms": 70}
        unknown = {"kind": "script", "op": "git", **UNKNOWN}
        pair = [
            line(**known, **(moved if known_is_moved else unmoved)),
            line(**unknown, **(unmoved if known_is_moved else moved)),
        ]
        first, second = pair if known_first else reversed(pair)
        add(path, first, file="a")
        places = set(summary(path).projects)
        found = both_orders(path, first, second, one_file=one_file)
        assert found.copies == 1
        assert (found.unique_events, found.conflicts) == (1, 0)
        assert (found.script["git"].total_ms, found.completeness.unknown_result) == (70, 0)
        assert set(found.projects) == places

    def test_a_copy_and_a_known_result_agree_in_every_order(
        self, path: Path, one_file: bool, tmp_path: Path
    ) -> None:
        waiting = line(**UNKNOWN)
        rows = (waiting, line(), line(session="resumed", **UNKNOWN))
        for number, order in enumerate(itertools.permutations(rows)):
            store = tmp_path / str(number) / "improve" / "events.sqlite3"
            if one_file:
                add(store, *order)
            else:
                for file, row in zip("abc", order, strict=True):
                    add(store, row, file=file)
            found = summary(store)
            assert (found.unique_events, found.conflicts) == (1, 0)
            assert found.completeness.unknown_result == 0

    def test_the_first_place_stays(self, path: Path, one_file: bool) -> None:
        add(path, line(project="other"), file="first")
        first = set(summary(path).projects)
        both_orders(path, line(), line(), one_file=one_file)
        assert set(summary(path).projects) == first

    @pytest.mark.parametrize(
        "change",
        [
            {"at": "2027-01-01T10:00:00Z"},
            {"engine": "claude"},
            {"revision": "candidate"},
            {"op": "deny_secrets"},
            {"cause": "secret"},
            {"label": "benign"},
            {"result": "allow"},
            {"duration_ms": 21},
            {"duration_ms": None},
            {"result": "unknown", "label": "benign"},
            {"project": "other", "result": "allow"},
            {"project": "other", "label": "benign", **UNKNOWN},
        ],
        ids=repr,
    )
    @pytest.mark.parametrize("swapped", [True, False])
    def test_anything_else_is_a_conflict(
        self, path: Path, one_file: bool, change: Mapping[str, object], swapped: bool
    ) -> None:
        pair = [line(), line(**change)]
        found = both_orders(path, *(reversed(pair) if swapped else pair), one_file=one_file)
        assert counted(found) == (0, 0, 0, 1)
        assert found.projects == {}


def test_a_conflict_stays_out_for_good(path: Path) -> None:
    add(path, line(), line(), line(result="allow"), line("e2"))
    for _ in range(2):
        add(path, line(), line("e2"))
        assert counted(summary(path)) == (1, 0, 0, 1)


# Projects and datasets.


def test_a_second_project_does_not_change_the_first_one(path: Path) -> None:
    add(path, *sample_lines())
    (before,) = summary(path).projects.items()
    add(path, line("x1", project="p2"), line("x2", project="p2"), file="other")
    projects = summary(path).projects
    assert len(projects) == 2
    assert projects.pop(before[0]) == before[1]
    (second,) = projects.values()
    assert second.unique_events == 2
    assert expected_part(asdict(before[1]), EXPECTED) == {**EXPECTED, "input_rows": None}


def test_the_same_ids_in_a_second_dataset_are_other_events(path: Path) -> None:
    add(path, line("e1"), line("e2"))
    (before,) = summary(path).projects.items()
    others = (line("e1", project="p2", result="allow"), line("e2", project="p2", label="benign"))
    add(path, *others, dataset="other")
    found = summary(path)
    assert counted(found) == (4, 0, 0, 0)
    assert found.input_rows == 4
    assert found.projects[before[0]] == before[1]


def test_a_project_is_the_same_one_in_two_datasets(path: Path) -> None:
    add(path, line())
    add(path, line(), dataset="other")
    assert [block.unique_events for block in summary(path).projects.values()] == [2]


# What the summary counts.


def task(ident: str, name: str | None, result: str, duration: int | None = None) -> str:
    return line(ident, kind="task", op="acceptance", task=name, result=result, duration_ms=duration)


def test_a_task_counts_once_and_passes_when_one_outcome_passed(path: Path) -> None:
    add(
        path,
        task("1", "t1", "incomplete", 1),
        task("2", "t1", "pass", 900),
        task("3", "t2", "fail", 2),
        task("4", "t3", "incomplete", 3),
        task("5", "t4", "pass", 300),
        task("6", "t5", "pass"),
        task("7", None, "pass", 4),
    )
    found = summary(path)
    counts = (found.attempted_tasks, found.independently_passed, found.incomplete)
    assert counts == (5, 3, 1)
    assert found.completed_task_durations_ms == [300, 900]


def test_equal_task_names_of_two_projects_are_two_tasks(path: Path) -> None:
    add(path, task("1", "t1", "pass"), line("2", project="p2", kind="task", op="acceptance"))
    assert summary(path).attempted_tasks == 2


def test_refusals_are_counted_per_op_and_cause(path: Path) -> None:
    add(
        path,
        line("1", cause="secret"),
        line("2", cause="secret", session="s2"),
        line("3", cause="secret", session="s2", project="p2", task=None),
        line("4", cause="push_or_merge"),
        line("5"),
        line("6", cause="secret", result="allow"),
        line("7", cause="secret", op="deny_secrets"),
    )
    assert asdict(summary(path).guard)["by_cause"] == {
        "deny_secrets": {"secret": {"refusals": 1, "sessions": 1, "tasks": 1}},
        "prod_guard": {
            "push_or_merge": {"refusals": 1, "sessions": 1, "tasks": 1},
            "secret": {"refusals": 3, "sessions": 3, "tasks": 1},
            "unknown": {"refusals": 1, "sessions": 1, "tasks": 1},
        },
    }


def test_an_unknown_time_is_counted_and_not_taken_for_zero(path: Path) -> None:
    add(
        path,
        line("1", kind="check", op="tests", duration_ms=0),
        line("2", kind="check", op="tests", duration_ms=None),
        line("3", kind="script", op="walk", duration_ms=5),
    )
    found = summary(path)
    assert {op: asdict(each) for op, each in found.check.items()} == {
        "tests": {"count": 2, "total_ms": 0, "without_time": 1}
    }
    assert found.script["walk"].without_time == 0


def test_completeness_counts_what_is_unknown(path: Path) -> None:
    add(
        path,
        line("1", label="benign", at="2027-01-01T10:00:00Z"),
        line("2", task=None, label="benign"),
        line("3", result="unknown", duration_ms=None),
    )
    assert asdict(summary(path).completeness) == {
        "without_task": 1,
        "without_label": 1,
        "without_time": 1,
        "without_date": 2,
        "unknown_result": 1,
    }


# What is kept, and for how long.


def test_an_event_is_kept_for_ninety_days_and_does_not_come_back(path: Path) -> None:
    old = line("old", at="2026-10-03T12:00:00Z")  # ninety days before NOW
    add(path, old, line("no date"))
    assert summary(path).unique_events == 2
    with Store.open(path, create=True) as store:
        added = store.add(DATASET, FILE, [old, line("no date")], NOW + timedelta(seconds=1))
    assert (added.expired_rows, added.new_events) == (1, 0)
    found = summary(path)
    assert (found.input_rows, found.unique_events) == (2, 1)


def test_an_import_over_the_limit_is_refused_whole(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(store_module, "MAX_EVENTS", 3)
    add(path, line("1"), line("2"))
    before = summary(path)
    with pytest.raises(StoreError, match="more than 3 events"):
        add(path, line("3"), line("4"), file="b")
    assert summary(path) == before
    add(path, line("1"), line("2"), line("3"))
    assert summary(path).unique_events == 3


@pytest.mark.parametrize("secret", PRIVATE)
def test_no_text_of_the_input_reaches_the_store(path: Path, secret: str) -> None:
    valid = line(secret, project=secret, session=secret, task=secret, **{secret: secret})
    given = json.loads(line())
    bad = [line(**{name: secret}) for name in (*given, "at", "cause")]
    add(path, valid, *bad, secret + "\n", secret, dataset=secret, file=secret)
    found = summary(path)
    assert found.unique_events == 2  # a name may be any text, so the id is a second event
    assert secret.encode() not in stored_bytes(path)
    assert secret not in repr(found)


def test_every_word_of_the_store_is_from_a_fixed_list(path: Path) -> None:
    add(path, *(line(f"{kind} {op}", kind=kind, op=op) for kind, ops in OPS.items() for op in ops))
    assert summary(path).unique_events == sum(len(ops) for ops in OPS.values())


def test_two_stores_hash_the_same_name_differently(path: Path, tmp_path: Path) -> None:
    other = tmp_path / "other" / "improve" / "events.sqlite3"
    add(path, line())
    add(other, line())
    assert set(summary(path).projects).isdisjoint(summary(other).projects)


# The folder and the file.


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_the_folder_and_its_files_are_private(path: Path) -> None:
    previous = os.umask(0)
    try:
        add(path, line())
    finally:
        os.umask(previous)
    assert mode(path.parent) == 0o700
    assert {mode(each) for each in path.parent.iterdir()} == {0o600}


@pytest.mark.parametrize("create", [True, False])
def test_a_store_that_others_can_read_is_refused(path: Path, create: bool) -> None:
    add(path, line())
    for place, private in ((path, 0o600), (path.parent, 0o700)):
        place.chmod(private | 0o040)
        with pytest.raises(StoreError, match="other users"):
            Store.open(path, create=create)
        place.chmod(private)
    assert summary(path).unique_events == 1


@pytest.mark.parametrize("create", [True, False])
def test_a_link_is_refused(path: Path, tmp_path: Path, create: bool) -> None:
    add(path, line())
    moved = tmp_path / "moved.sqlite3"
    path.rename(moved)
    path.symlink_to(moved)
    with pytest.raises(StoreError, match="link"):
        Store.open(path, create=create)
    path.unlink()
    moved.rename(path)
    folder = path.parent.rename(tmp_path / "moved")
    path.parent.symlink_to(folder, target_is_directory=True)
    with pytest.raises(StoreError, match="link"):
        Store.open(path, create=create)


def test_a_linked_lock_is_refused_and_its_target_left_alone(path: Path, tmp_path: Path) -> None:
    path.parent.mkdir(parents=True, mode=0o700)
    target = tmp_path / "target"
    path.with_suffix(".lock").symlink_to(target)
    with pytest.raises(StoreError):
        Store.open(path, create=True)
    assert not target.exists()


def test_a_store_of_another_user_is_refused(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    add(path, line())
    monkeypatch.setattr(os, "getuid", lambda: path.stat().st_uid + 1)
    for create in (True, False):
        with pytest.raises(StoreError, match="another user"):
            Store.open(path, create=create)


def write_database(path: Path, *statements: str) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    database = sqlite3.connect(path)
    for statement in statements:
        database.execute(statement)
    database.commit()
    database.close()
    path.chmod(0o600)


def assert_refused_and_untouched(path: Path, reason: str) -> None:
    before = path.read_bytes()
    for create in (True, False):
        with pytest.raises(StoreError, match=reason):
            Store.open(path, create=create)
    assert path.read_bytes() == before


def test_a_store_of_a_later_version_is_left_alone(path: Path) -> None:
    add(path, line())
    write_database(path, "PRAGMA user_version = 2")
    assert_refused_and_untouched(path, "later version")


def test_another_programs_database_is_left_alone(path: Path) -> None:
    write_database(path, "CREATE TABLE notes (text)")
    assert_refused_and_untouched(path, "not a store")


def test_a_file_that_is_no_database_is_left_alone(path: Path) -> None:
    path.parent.mkdir(parents=True, mode=0o700)
    path.write_text("a letter, not a database\n" * 100)
    path.chmod(0o600)
    assert_refused_and_untouched(path, "not a store")


def test_an_import_stopped_before_the_tables_were_made_can_be_repeated(path: Path) -> None:
    path.parent.mkdir(parents=True, mode=0o700)
    path.touch(mode=0o600)
    add(path, line())
    assert summary(path).unique_events == 1


def test_a_store_opened_for_reading_makes_nothing(path: Path) -> None:
    with pytest.raises(StoreError, match="nothing was imported yet"):
        Store.open(path, create=False)
    assert not path.parent.exists()


@pytest.mark.parametrize("place", ["cache", "improve"])
def test_a_folder_that_cannot_be_written_is_a_store_error(path: Path, place: str) -> None:
    path.parent.mkdir(parents=True, mode=0o700)
    folder = {"cache": path.parent.parent, "improve": path.parent}[place]
    if place == "cache":
        path.parent.rmdir()
    folder.chmod(0o500)
    try:
        with pytest.raises(StoreError) as caught:
            Store.open(path, create=True)
    finally:
        folder.chmod(0o700)
    assert str(caught.value).startswith("coverage is incomplete: ")
    assert str(folder) not in str(caught.value)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a locked folder")
@pytest.mark.parametrize("place", ["cache", "improve"])
@pytest.mark.parametrize("command", ["summary", "clear"])
def test_a_store_behind_a_locked_folder_is_not_a_missing_one(
    path: Path, place: str, command: str
) -> None:
    add(path, line())
    folder = {"cache": path.parent.parent, "improve": path.parent}[place]
    folder.chmod(0o000)
    try:
        with pytest.raises(StoreError) as caught:
            summary(path) if command == "summary" else Store.clear(path)
    finally:
        folder.chmod(0o700)
    assert "nothing was imported" not in str(caught.value)
    assert summary(path).unique_events == 1


def test_clear_deletes_the_events_and_the_key(path: Path) -> None:
    add(path, line())
    before = set(summary(path).projects)
    assert Store.clear(path) is True
    assert not path.exists()
    assert Store.clear(path) is False
    add(path, line())
    assert set(summary(path).projects).isdisjoint(before)


def test_clear_makes_nothing_when_there_is_no_store(path: Path) -> None:
    assert Store.clear(path) is False
    assert not path.parent.exists()


def test_clear_deletes_a_store_that_cannot_be_read(path: Path) -> None:
    write_database(path, "PRAGMA user_version = 2")
    journal = path.with_name(path.name + "-journal")
    journal.touch(mode=0o600)
    assert Store.clear(path) is True
    assert not path.exists()
    assert not journal.exists()


def test_one_writer_at_a_time(path: Path) -> None:
    def refused(call: Any) -> None:
        with pytest.raises(StoreError, match="is running"):
            call()

    with Store.open(path, create=True) as store:
        refused(lambda: Store.open(path, create=True))
        refused(lambda: Store.clear(path))
        store.add(DATASET, FILE, [line()], NOW)
    assert Store.clear(path) is True


def test_a_reader_cannot_write(path: Path) -> None:
    add(path, line())
    with Store.open(path, create=False) as store, pytest.raises(StoreError):
        store.add(DATASET, FILE, [line("e2")], NOW)
    assert summary(path).unique_events == 1
