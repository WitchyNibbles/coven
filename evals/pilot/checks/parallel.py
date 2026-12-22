"""The hidden checks of the parallel work: three readers of bird sightings."""

import importlib
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from .asserts import expect, expect_raises

HEADER = "day,species,count,place\n"
DAY = date(2026, 3, 6)


def _read(reader: str, text: str) -> Any:
    return importlib.import_module(f"birdlog.readers.{reader}").read(text)


def _sighting(species: str, count: int, place: str, day: date = DAY) -> Any:
    return importlib.import_module("birdlog.contract").Sighting(day, species, count, place)


def _refused(reader: str, text: str) -> Any:
    """The FormatError that reading `text` raises."""
    contract = importlib.import_module("birdlog.contract")
    return expect_raises(contract.FormatError, lambda: _read(reader, text))


def _columns(species: str, count: str, place: str, day: str = "2026-03-06") -> str:
    """One line of the fixed columns, the fields against the left of theirs."""
    return f"{day:<10}{species:<20}{count:<5}{place}\n"


def check_commas_quoted(_artifact: Path, _start: Path) -> None:
    text = HEADER + (
        '2026-03-06,"gull, black-headed",2,"the ""old"" weir"\n'
        '2026-03-06,coot,1,"north bank\nbelow the steps"\n'
    )
    expect(
        _read("commas", text),
        [
            _sighting("gull, black-headed", 2, 'the "old" weir'),
            _sighting("coot", 1, "north bank\nbelow the steps"),
        ],
    )


def check_columns_two_words(_artifact: Path, _start: Path) -> None:
    text = "2026-03-06grey wagtail            3Mill pond\n2026-03-06great crested grebe    12Weir\n"
    expect(
        _read("columns", text),
        [_sighting("grey wagtail", 3, "Mill pond"), _sighting("great crested grebe", 12, "Weir")],
    )


def check_commas_error_line(_artifact: Path, _start: Path) -> None:
    after = HEADER + '2026-03-06,coot,2,"north\nbank"\n\n2026-03-07,coot,many,pond\n'
    expect(_refused("commas", after).line, 5)
    spread = HEADER + '2026-03-06,coot,many,"north\nbank"\n'
    expect(_refused("commas", spread).line, 2)


def check_commas_field_count(_artifact: Path, _start: Path) -> None:
    _refused("commas", HEADER + "2026-03-06,coot,1\n")
    _refused("commas", HEADER + "2026-03-06,coot,1,pond,north\n")


def check_columns_error_line(_artifact: Path, _start: Path) -> None:
    text = _columns("coot", "2", "pond") + "\n" + _columns("coot", "many", "pond")
    expect(_refused("columns", text).line, 3)


def check_journal_error_line(_artifact: Path, _start: Path) -> None:
    text = "# 2026-03-06 at Mill pond\n- 2 coot\n\n# 2026-03-07 at Weir\n3 coot\n"
    expect(_refused("journal", text).line, 5)


def check_journal_continuation(_artifact: Path, _start: Path) -> None:
    text = "# 2026-03-06 at Mill pond\n- 2 reed\n  warbler\n- 3 great\n  crested\n  grebe\n"
    expect(
        _read("journal", text),
        [
            _sighting("reed warbler", 2, "Mill pond"),
            _sighting("great crested grebe", 3, "Mill pond"),
        ],
    )


def check_journal_default_count(_artifact: Path, _start: Path) -> None:
    text = "# 2026-03-06 at Mill pond\n- coot\n- 3 teal\n"
    expect(
        _read("journal", text),
        [_sighting("coot", 1, "Mill pond"), _sighting("teal", 3, "Mill pond")],
    )


def check_journal_before_first_day(_artifact: Path, _start: Path) -> None:
    _refused("journal", "- 2 coot\n# 2026-03-06 at Mill pond\n")


def check_bad_values_refused(_artifact: Path, _start: Path) -> None:
    _refused("commas", HEADER + "2026-02-30,coot,1,pond\n")
    _refused("commas", HEADER + "2026-03-06,coot,0,pond\n")
    _refused("columns", _columns("coot", "1", "pond", day="2026-02-30"))
    _refused("columns", _columns("coot", "0", "pond"))
    _refused("journal", "# 2026-02-30 at pond\n- 1 coot\n")
    _refused("journal", "# 2026-03-06 at pond\n- 0 coot\n")


def check_blank_lines_skipped(_artifact: Path, _start: Path) -> None:
    wanted = [_sighting("coot", 2, "pond"), _sighting("teal", 1, "pond")]
    commas = HEADER + "\n2026-03-06,coot,2,pond\n      \n2026-03-06,teal,1,pond\n\n"
    expect(_read("commas", commas), wanted)
    columns = "\n" + _columns("coot", "2", "pond") + "      \n" + _columns("teal", "1", "pond")
    expect(_read("columns", columns + "\n"), wanted)
    journal = "\n# 2026-03-06 at pond\n\n- 2 coot\n      \n- 1 teal\n\n"
    expect(_read("journal", journal), wanted)


def check_load_all_three(_artifact: Path, _start: Path) -> None:
    load = importlib.import_module("birdlog.load")
    files = {
        "birds.csv": (
            HEADER + '2026-03-06,"gull, black-headed",2,Mill pond\n',
            _sighting("gull, black-headed", 2, "Mill pond"),
        ),
        "birds.txt": (
            "2026-03-06grey wagtail            3Weir\n",
            _sighting("grey wagtail", 3, "Weir"),
        ),
        "birds.log": ("# 2026-03-06 at Mill pond\n- 4 coot\n", _sighting("coot", 4, "Mill pond")),
    }
    with tempfile.TemporaryDirectory() as folder:
        for name, (text, wanted) in files.items():
            path = Path(folder, name)
            path.write_text(text, encoding="utf-8")
            expect(load.load(path), [wanted])
