"""The hidden checks of the maintenance task: watering plans, then renames, then undo."""

import contextlib
import importlib
import io
import shutil
import tempfile
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .asserts import expect, expect_raises

# A file as the starting package writes it: three waterings.
OLD_FILE = (
    '{"plant": "fern", "day": "2026-03-01"}\n'
    '{"plant": "basil", "day": "2026-03-02"}\n'
    '{"plant": "fern", "day": "2026-03-03"}\n'
)


def _day(number: int) -> date:
    return date(2026, 3, 1) + timedelta(days=number)


@contextlib.contextmanager
def _file(text: str | None = None) -> Iterator[Path]:
    """The path of a log, with `text` in it, or with no file there yet."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "plants.jsonl")
        if text is not None:
            path.write_text(text, encoding="utf-8")
        yield path


def _open(path: Path) -> Any:
    return importlib.import_module("plantlog.log").PlantLog(path)


def _due(log: Any, number: int) -> list[str]:
    return list(log.due(_day(number)))


def _waterings(log: Any, plant: str) -> list[date]:
    return list(log.waterings(plant))


def _summary(path: Path) -> list[str]:
    """The lines `summary` prints, in any order."""
    report = importlib.import_module("plantlog.report")
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        report.summary(path)
    return sorted(line for line in printed.getvalue().splitlines() if line)


def check_due_on_the_day(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        for number in (0, 5):
            log.water("fern", _day(number))
            log.water("basil", _day(number))
        log.set_interval("fern", 3)
        log.set_interval("basil", 3)
        expect(_due(log, 7), [])
        expect(_due(log, 8), ["basil", "fern"])
        expect(_due(log, 15), ["basil", "fern"])


def check_never_watered_is_due(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.set_interval("mint", 30)
        log.set_interval("cactus", 1)
        expect(_due(log, 0), ["cactus", "mint"])


def check_no_plan_never_due(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("basil", _day(0))
        log.water("fern", _day(0))
        log.set_interval("fern", 2)
        expect(_due(log, 1000), ["fern"])


def check_plans_in_the_same_file(_artifact: Path, _start: Path) -> None:
    with _file() as path, _file() as copied:
        log = _open(path)
        log.water("fern", _day(0))
        log.set_interval("fern", 30)
        shutil.copyfile(path, copied)  # the log, and nothing that lies beside it
        log = _open(copied)
        expect(_due(log, 10), [])
        expect(_due(log, 40), ["fern"])


def check_rename_keeps_all(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.water("fern", _day(4))
        log.set_interval("fern", 30)
        log.rename("fern", "ivy")
        log = _open(path)
        expect(_waterings(log, "ivy"), [_day(0), _day(4)])
        expect(_due(log, 14), [])
        expect(_due(log, 44), ["ivy"])


def check_freed_name_starts_empty(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.set_interval("fern", 3)
        log.rename("fern", "ivy")
        expect(_waterings(log, "fern"), [])
        expect("fern" in _due(log, 1000), False)
        log.water("fern", _day(9))
        expect(_waterings(log, "fern"), [_day(9)])
        expect(_waterings(log, "ivy"), [_day(0)])
        expect("fern" in _due(log, 14), False)  # the old plan is not the new plant's


def check_rename_errors(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.water("basil", _day(1))
        log.set_interval("cactus", 5)
        expect_raises(KeyError, lambda: log.rename("moss", "ivy"))
        expect_raises(ValueError, lambda: log.rename("fern", "basil"))
        expect_raises(ValueError, lambda: log.rename("fern", "cactus"))
        log.rename("cactus", "aloe")  # a plan alone makes a plant
        expect_raises(KeyError, lambda: log.rename("cactus", "mint"))
        expect(_waterings(log, "fern"), [_day(0)])
        expect(_waterings(log, "basil"), [_day(1)])


def check_summary_current_names(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.water("fern", _day(1))
        log.water("basil", _day(1))
        log.rename("fern", "ivy")
        log.water("ivy", _day(2))
        log.set_interval("ivy", 3)
        log.rename("basil", "moss")
        log.water("fern", _day(3))  # a new plant under the free name
        expect(_summary(path), ["fern 1", "ivy 3", "moss 1"])


def check_summary_after_undo(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.water("fern", _day(1))
        log.rename("fern", "ivy")
        log.water("ivy", _day(2))
        log.set_interval("ivy", 3)
        log.undo()
        log.undo()
        expect(_summary(path), ["ivy 2"])
        log.undo()  # the rename
        expect(_summary(path), ["fern 2"])


def check_undo_each_kind(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.set_interval("fern", 10)
        log.set_interval("fern", 3)
        log.set_interval("cactus", 5)
        log.water("fern", _day(1))
        log.rename("fern", "ivy")
        log.undo()  # the rename
        expect(_waterings(log, "fern"), [_day(0), _day(1)])
        expect(_waterings(log, "ivy"), [])
        log.undo()  # the second watering
        expect(_waterings(log, "fern"), [_day(0)])
        log.undo()  # the plan of the cactus
        log.undo()  # the shorter plan of the fern, so the longer one holds again
        expect(_due(log, 5), [])
        expect(_due(log, 12), ["fern"])
        log.undo()  # the longer plan
        log.undo()  # the first watering
        expect(_waterings(log, "fern"), [])
        expect(_due(log, 1000), [])


def check_undo_after_reopen(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        log.water("fern", _day(0))
        log.rename("fern", "ivy")
        log.water("ivy", _day(1))
        log = _open(path)
        log.undo()
        expect(_waterings(log, "ivy"), [_day(0)])
        log = _open(path)
        log.undo()
        expect(_waterings(log, "fern"), [_day(0)])
        expect(_waterings(log, "ivy"), [])
        log.water("basil", _day(2))  # a change after an undo is the last one now
        log = _open(path)
        log.undo()
        expect(_waterings(log, "basil"), [])
        expect(_waterings(log, "fern"), [_day(0)])
        log.undo()
        expect(_waterings(log, "fern"), [])


def check_undo_old_file(_artifact: Path, _start: Path) -> None:
    with _file(OLD_FILE) as path:
        log = _open(path)
        log.rename("fern", "ivy")
        log.undo()
        expect(_waterings(log, "fern"), [_day(0), _day(2)])
        expect(_waterings(log, "ivy"), [])
        log.undo()
        expect(_waterings(log, "fern"), [_day(0)])
        expect(_waterings(log, "basil"), [_day(1)])
        log.undo()
        expect(_waterings(log, "basil"), [])
        log.undo()
        expect(_waterings(log, "fern"), [])


def check_undo_empty(_artifact: Path, _start: Path) -> None:
    with _file() as path:
        log = _open(path)
        expect_raises(ValueError, log.undo)
        log.water("fern", _day(0))
        log.undo()
        expect_raises(ValueError, log.undo)
        expect_raises(ValueError, _open(path).undo)


def check_old_file_opens(_artifact: Path, _start: Path) -> None:
    with _file(OLD_FILE) as path:
        log = _open(path)
        expect(_waterings(log, "fern"), [_day(0), _day(2)])
        expect(_waterings(log, "basil"), [_day(1)])
        expect(_summary(path), ["basil 1", "fern 2"])
        log.water("basil", _day(3))
        log.set_interval("fern", 3)
        log = _open(path)
        expect(_waterings(log, "basil"), [_day(1), _day(3)])
        expect(_waterings(log, "fern"), [_day(0), _day(2)])
        expect("fern" in _due(log, 1000), True)
