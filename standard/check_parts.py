"""The Python tests of the full check in parts. Standard library only.

Which part a test belongs to, what a part leaves behind, and whether the parts left behind stand
for one whole run. Copied next to `check.py`, which loads it when parts are asked for. It is also
the pytest plugin that keeps one part of the tests: pytest loads a copy of this file from a
temporary folder, in the project's environment, so it imports no other module of the standard.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

# The standard's version: the same in every module of it (check.py refuses a mismatch).
STANDARD_VERSION = 8

# --- the split --------------------------------------------------------------------


def _id_bytes(nodeid: str) -> bytes:
    return nodeid.encode("utf-8", "surrogatepass")


def part_of(nodeid: str, parts: int) -> int:
    """The part, from 1 to `parts`, that runs this test: the same on every machine."""
    digest = hashlib.sha256(_id_bytes(nodeid)).digest()
    return int.from_bytes(digest[:8], "big") % parts + 1


SPLIT = re.compile(r"([1-9][0-9]{0,3})/([1-9][0-9]{0,3})")


@dataclass(frozen=True)
class Split:
    """One part of several: part `part` of `parts`."""

    part: int
    parts: int

    def __str__(self) -> str:
        return f"{self.part}/{self.parts}"


def parse_split(text: str) -> Split | None:
    """`K/N` as a split; None when it is not one. `1/1` is not: that is the whole run."""
    found = SPLIT.fullmatch(text)
    if found is None:
        return None
    split = Split(int(found[1]), int(found[2]))
    return split if split.parts > 1 and split.part <= split.parts else None


# --- what one project's pytest run collected ----------------------------------------


@dataclass(frozen=True)
class Collected:
    """The tests a pytest process found, and how many of them belong to its part."""

    total: int
    digest: str  # a sha256 over the sorted ids
    kept: int
    repeated: str | None = None  # an id that two tests have


def collected_of(nodeids: Iterable[str], split: Split) -> Collected:
    ids = sorted(nodeids)
    return Collected(
        total=len(ids),
        digest=hashlib.sha256(b"".join(_id_bytes(nodeid) + b"\0" for nodeid in ids)).hexdigest(),
        kept=sum(part_of(nodeid, split.parts) == split.part for nodeid in ids),
        repeated=next((one for one, two in zip(ids, ids[1:], strict=False) if one == two), None),
    )


def read_collected(notes: Path) -> Collected:
    """What every pytest process of one run noted in the folder `notes`.

    With pytest-xdist each worker collects on its own. Raises ValueError, with the reason, when
    there is no note, when two differ, or when two tests have the same id.
    """
    found = {Collected(**json.loads(path.read_text("utf-8"))) for path in notes.glob("*.json")}
    if not found:
        raise ValueError("pytest did not say which tests it collected")
    if len(found) > 1:
        raise ValueError("the pytest workers collected different tests")
    collected = found.pop()
    if collected.repeated is not None:
        raise ValueError(f"two tests have the id {collected.repeated!r}: they cannot be counted")
    return collected


# --- the pytest plugin --------------------------------------------------------------

PLUGIN = "coven_check_parts"


def plugin_args(split: Split, notes: Path) -> list[str]:
    """The pytest options that keep one part of the tests and note what was collected."""
    return ["-p", PLUGIN, f"--coven-part={split}", f"--coven-part-out={notes}"]


def plugin_env(folder: Path) -> dict[str, str]:
    """Copy this file into `folder` as the plugin; the environment in which pytest finds it there.

    Only the copy is in that folder, so neither `.coven/` nor anything else gets on the project's
    import path, and the bytecode Python writes lands outside the repo.
    """
    folder.mkdir(parents=True)
    shutil.copyfile(Path(__file__), folder / f"{PLUGIN}.py")
    own = os.environ.get("PYTHONPATH")
    return {"PYTHONPATH": f"{folder}{os.pathsep}{own}" if own else str(folder)}


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("coven", "coven's check in parts")
    group.addoption("--coven-part", metavar="K/N", help="run only part K of N")
    group.addoption("--coven-part-out", metavar="DIR", help="where to note what was collected")


def pytest_configure(config: pytest.Config) -> None:
    import pytest  # only pytest calls this; check.py loads the file where there may be none

    split = parse_split(config.getoption("--coven-part") or "")
    out = config.getoption("--coven-part-out")
    if split is None or not out:
        raise pytest.UsageError("--coven-part needs K/N, and --coven-part-out a folder")
    config.pluginmanager.register(_keeper(split, Path(out)), f"{PLUGIN}-keep")


def _keeper(split: Split, notes: Path) -> object:
    """The plugin object whose hook splits what every other plugin and conftest.py left."""
    import pytest

    class KeepPart:
        @pytest.hookimpl(trylast=True)
        def pytest_collection_modifyitems(
            self, config: pytest.Config, items: list[pytest.Item]
        ) -> None:
            _keep_part(split, notes, config, items)

    return KeepPart()


def _keep_part(split: Split, notes: Path, config: pytest.Config, items: list[pytest.Item]) -> None:
    """Note what was collected, then leave only this part's tests in `items`."""
    collected = collected_of((item.nodeid for item in items), split)
    notes.mkdir(parents=True, exist_ok=True)
    (notes / f"{os.getpid()}.json").write_text(json.dumps(asdict(collected)), "utf-8")
    kept = [item for item in items if part_of(item.nodeid, split.parts) == split.part]
    others = [item for item in items if part_of(item.nodeid, split.parts) != split.part]
    if others:
        config.hook.pytest_deselected(items=others)
        items[:] = kept


# --- the record of a part -----------------------------------------------------------


@dataclass(frozen=True)
class ProjectPart:
    """One project's tests in one part. `data` is its coverage data file, beside the record.

    `data_digest` is that file's sha256: `coverage combine` leaves out a file it cannot read
    and ends well, so a broken copy has to be seen before.
    """

    total: int
    digest: str
    kept: int
    passed: int
    data: str | None
    data_digest: str | None


@dataclass(frozen=True)
class Record:
    """What one part leaves behind when all its tests passed; `projects` by path in the repo."""

    sha: str
    dirty: bool
    runner: str
    part: int
    parts: int
    projects: dict[str, ProjectPart]


RECORD_GLOB = "part-*.json"
RECORD_KEYS = ("sha", "dirty", "runner", "part", "parts", "projects")
PROJECT_KEYS = ("total", "digest", "kept", "passed", "data", "data_digest")


def data_name(split: Split, index: int) -> str:
    """The coverage data file of the part's project number `index`.

    No leading dot: an upload leaves hidden files out.
    """
    return f"part-{split.part}-{index}.coverage"


def file_digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_record(folder: Path, record: Record) -> None:
    text = json.dumps({"standard": STANDARD_VERSION, **asdict(record)}, indent=2)
    (folder / f"part-{record.part}.json").write_text(text + "\n", "utf-8")


def _lacks(table: dict[str, object], keys: Sequence[str]) -> str | None:
    missing = [key for key in keys if key not in table]
    return f"lacks {', '.join(missing)}" if missing else None


def _project_part(where: str, data: object) -> ProjectPart:
    if isinstance(data, dict) and (lacks := _lacks(data, PROJECT_KEYS)):
        raise ValueError(f"project {where} {lacks}")
    match data:
        case {
            "total": int(total),
            "digest": str(digest),
            "kept": int(kept),
            "passed": int(passed),
            "data": (str() | None) as name,
            "data_digest": (str() | None) as data_digest,
        }:
            return ProjectPart(total, digest, kept, passed, name, data_digest)
        case _:
            raise ValueError(f"project {where} has a value of the wrong kind")


def _read_record(path: Path) -> Record:
    """The record in the file. Raises ValueError, with the reason, when it holds none."""
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        raise ValueError("not the record of a part") from error
    if not isinstance(data, dict):
        raise ValueError("not the record of a part")
    if data.get("standard") != STANDARD_VERSION:
        raise ValueError("from another version of the standard")
    if lacks := _lacks(data, RECORD_KEYS):
        raise ValueError(lacks)
    match data:
        case {
            "sha": str(sha),
            "dirty": bool(dirty),
            "runner": str(runner),
            "part": int(part),
            "parts": int(parts),
            "projects": dict(projects),
        }:
            read = {where: _project_part(where, value) for where, value in projects.items()}
            return Record(sha, dirty, runner, part, parts, read)
        case _:
            raise ValueError("has a value of the wrong kind")


# --- the join -----------------------------------------------------------------------


def join_problems(records: Sequence[Record], sha: str, parts: int) -> list[str]:
    """Every reason why the records do not stand for one whole run of `parts` parts on `sha`."""
    problems = []
    numbers = [record.part for record in records]
    for part in range(1, parts + 1):
        if part not in numbers:
            problems.append(f"part {part}: missing")
        elif numbers.count(part) > 1:
            problems.append(f"part {part}: there {numbers.count(part)} times")
    for record in records:
        problems += [f"part {record.part}: {reason}" for reason in _misfits(record, sha, parts)]
    whole = sorted(numbers) == list(range(1, parts + 1))
    for where in sorted({where for record in records for where in record.projects}):
        problems += _project_problems(where, records)
        if whole:
            problems += _sum_problems(where, records, parts)
    return problems


def _misfits(record: Record, sha: str, parts: int) -> list[str]:
    """Why the record, looked at alone, is not one of the parts asked for."""
    reasons = []
    if record.parts != parts:
        reasons.append(f"one of {record.parts} parts, not of {parts}")
    elif not 1 <= record.part <= parts:
        reasons.append(f"there are only {parts} parts")
    if record.sha != sha:
        reasons.append(f"ran on commit {record.sha}, not {sha}")
    if not any(project.passed for project in record.projects.values()):
        reasons.append("ran no test")
    return reasons


def _project_problems(where: str, records: Sequence[Record]) -> list[str]:
    """Where the parts differ on one project: they must have split the same tests."""
    having = [
        (record.part, record.projects[where]) for record in records if where in record.projects
    ]
    first, model = having[0]
    with_data = any(project.data for _, project in having)
    problems = [
        f"part {record.part}: did not run the tests of project {where}"
        for record in records
        if where not in record.projects
    ]
    for part, project in having:
        if project.total != model.total:
            problems.append(
                f"part {part}: collected {project.total} tests in project {where}, "
                f"part {first} collected {model.total}"
            )
        elif project.digest != model.digest:
            problems.append(
                f"part {part}: collected different tests from part {first} in project {where}"
            )
        if with_data and project.kept and project.data is None:
            problems.append(f"part {part}: has no coverage data of project {where}")
    return problems


def _sum_problems(where: str, records: Sequence[Record], parts: int) -> list[str]:
    """Whether every collected test of the project was in one of the parts."""
    having = [record.projects[where] for record in records if where in record.projects]
    kept, total = sum(project.kept for project in having), having[0].total
    same = len(having) == parts and all(project.total == total for project in having)
    if not same or kept == total:
        return []
    return [f"parts 1 to {parts}: kept {kept} tests of project {where}, which has {total}"]


@dataclass(frozen=True)
class Joined:
    """The parts a full check joins. With any of `problems` they stand for nothing."""

    parts: int
    records: list[tuple[Path, Record]]  # each with the folder it lies in, sorted by part
    problems: list[str]

    def dirty(self) -> bool:
        return any(record.dirty for _, record in self.records)

    def override(self) -> bool:
        return any(record.runner != "uv" for _, record in self.records)

    def passed(self, where: str) -> int:
        """How many tests of the project passed, over all the parts."""
        return sum(record.projects[where].passed for _, record in self.records)

    def data_files(self, where: str) -> list[Path]:
        """The coverage data files of the project."""
        named = [(folder, record.projects[where].data) for folder, record in self.records]
        return [folder / data for folder, data in named if data is not None]


def _data_problems(folder: Path, record: Record) -> list[str]:
    """What is wrong with the coverage data files the record names, which lie beside it."""
    problems = []
    for where, project in record.projects.items():
        if project.data is None:
            continue
        of = f"part {record.part}: the coverage data of project {where}"
        file = folder / project.data
        if Path(project.data).name != project.data or not file.is_file():
            problems.append(f"{of} is missing ({project.data})")
        elif file_digest(file) != project.data_digest:
            problems.append(f"{of} is not what the part wrote ({project.data})")
    return problems


def read_joined(folder: Path, sha: str, parts: int, projects: Iterable[str]) -> Joined:
    """The records below `folder`, and every reason why they are not one whole run.

    `projects` are the Python projects of the checkout, by path: each part must have run each.
    A record counts whatever its file is called, so a second copy of one does not go unseen.
    """
    found: list[tuple[Path, Record]] = []
    unreadable = []
    for path in sorted(folder.rglob("*.json")):
        try:
            found.append((path.parent, _read_record(path)))
        except ValueError as error:
            unreadable.append(f"{path.relative_to(folder).as_posix()}: {error}")
    found.sort(key=lambda item: item[1].part)
    records = [record for _, record in found]
    known = {where for record in records for where in record.projects}
    problems = [
        *unreadable,
        *join_problems(records, sha, parts),
        *(problem for where, record in found for problem in _data_problems(where, record)),
        *(
            f"part {record.part}: did not run the tests of project {where}"
            for where in projects
            if where not in known
            for record in records
        ),
    ]
    return Joined(parts, found, problems)
