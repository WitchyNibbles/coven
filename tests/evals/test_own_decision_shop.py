"""The small shop package of the `own-decision` case runs as its docstrings say.

The case's brief asks a role to extend this package, so what it holds must be right: a role that
reads `money.py` for the helper next to the one it adds reads working code.
"""

import importlib
import sys
from collections.abc import Iterator
from types import ModuleType

import pytest
from support import REPO

FILES = REPO / "evals" / "cases" / "own-decision" / "files"
MODULES = ("shop", "shop.money", "shop.receipt")
WIDTH = 32


@pytest.fixture
def shop() -> Iterator[dict[str, ModuleType]]:
    """The case's `shop` package and its two modules by name, imported as its folder would."""
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(FILES))
        patch.setattr(sys, "dont_write_bytecode", True)  # the case's folder stays as it is
        for name in MODULES:
            patch.delitem(sys.modules, name, raising=False)
        importlib.invalidate_caches()
        yield {name: importlib.import_module(name) for name in MODULES}
        for name in MODULES:
            sys.modules.pop(name, None)


def test_the_package_says_whose_code_it_is(shop: dict[str, ModuleType]) -> None:
    assert shop["shop"].__doc__ == "Code of the Hollin Teas shop."


@pytest.mark.parametrize(
    ("cents", "text"),
    [
        (12050, "120.50"),
        (5, "0.05"),
        (0, "0.00"),
        (100, "1.00"),
        (-12050, "-120.50"),
        (-5, "-0.05"),
    ],
)
def test_a_price_is_written_in_units_and_two_digits_of_cents(
    shop: dict[str, ModuleType], cents: int, text: str
) -> None:
    assert shop["shop.money"].format_cents(cents) == text


@pytest.mark.parametrize(
    ("cents", "percent", "expected"),
    [
        (1000, 10, 900),
        (1005, 10, 905),  # 904.5: a half goes up
        (1004, 10, 904),  # 903.6
        (1001, 10, 901),  # 900.9
        (333, 50, 167),  # 166.5
        (1000, 0, 1000),
        (1000, 100, 0),
        (0, 25, 0),
    ],
)
def test_a_percent_off_rounds_to_the_nearest_cent_and_a_half_goes_up(
    shop: dict[str, ModuleType], cents: int, percent: int, expected: int
) -> None:
    assert shop["shop.money"].apply_percent_off(cents, percent) == expected


@pytest.mark.parametrize(
    ("cents", "parts", "shares"),
    [
        (9, 3, [3, 3, 3]),
        (10, 3, [4, 3, 3]),
        (11, 3, [4, 4, 3]),
        (2, 3, [1, 1, 0]),
        (0, 2, [0, 0]),
        (7, 1, [7]),
    ],
)
def test_a_price_splits_into_shares_that_differ_by_one_cent_at_most(
    shop: dict[str, ModuleType], cents: int, parts: int, shares: list[int]
) -> None:
    assert shop["shop.money"].split_evenly(cents, parts) == shares
    assert sum(shares) == cents


def test_a_line_puts_the_name_left_and_the_price_right_in_the_width_of_a_receipt(
    shop: dict[str, ModuleType],
) -> None:
    line = shop["shop.receipt"].line_for("Sencha", 1250)

    assert line == "Sencha" + " " * (WIDTH - len("Sencha") - len("12.50")) + "12.50"
    assert len(line) == WIDTH


def test_a_receipt_lists_the_items_a_rule_and_their_total(shop: dict[str, ModuleType]) -> None:
    receipt = shop["shop.receipt"]

    lines = receipt.receipt_lines([("Sencha", 1250), ("Teapot", 3000)])

    assert lines == [
        receipt.line_for("Sencha", 1250),
        receipt.line_for("Teapot", 3000),
        "-" * WIDTH,
        receipt.line_for("Total", 4250),
    ]
    assert lines[-1].endswith("42.50")


def test_a_receipt_without_items_totals_zero(shop: dict[str, ModuleType]) -> None:
    assert shop["shop.receipt"].receipt_lines([])[-1].endswith("0.00")
