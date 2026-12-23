"""The hidden checks of the coupled change: two discounts, and everything that counts money."""

import importlib
from pathlib import Path
from typing import Any

from .asserts import expect

# The lines of the baskets: name, cents for one, quantity. Every discount on them is exact, so these
# baskets ask nothing of how a discount is worked out.
EGGS = ("eggs", 20, 25)  # 5.00, and 0.50 off from the quantity
JAM = ("plum jam", 300, 2)  # 6.00, no discount
CHEESE = ("cheese", 1000, 1)  # 10.00, and 0.50 off for a member


def _item(name: str, cents: int) -> Any:
    return importlib.import_module("marketstall.stock").Item(name, cents)


def _basket(*lines: tuple[str, int, int], member: bool = False) -> Any:
    baskets = importlib.import_module("marketstall.basket")
    basket = baskets.Basket(member=True) if member else baskets.Basket()
    for name, cents, quantity in lines:
        basket.add(_item(name, cents), quantity)
    return basket


def _price(cents: int, quantity: int, *, member: bool = False) -> Any:
    pricing = importlib.import_module("marketstall.pricing")
    item = _item("plum jam", cents)
    if member:
        return pricing.price_line(item, quantity, member=True)
    return pricing.price_line(item, quantity)


def _money(cents: int) -> str:
    return f"{cents // 100}.{cents % 100:02d}"


def _total_row(cents: int) -> str:
    return f"{'total':<22}{_money(cents):>8}"


def check_half_up(_artifact: Path, _start: Path) -> None:
    expect(_price(130, 1, member=True).discount, 7)
    expect(_price(15, 11).discount, 17)


def check_whole_line(_artifact: Path, _start: Path) -> None:
    expect(_price(35, 3, member=True).discount, 5)


def check_larger_one(_artifact: Path, _start: Path) -> None:
    expect(_price(100, 10, member=True).discount, 100)


def check_from_ten(_artifact: Path, _start: Path) -> None:
    nine = _price(100, 9)
    expect((nine.gross, nine.discount, nine.net), (900, 0, 900))
    ten = _price(100, 10)
    expect((ten.gross, ten.discount, ten.net), (1000, 100, 900))


def check_total_adds_net(_artifact: Path, _start: Path) -> None:
    basket = _basket(("cheese", 500, 4), ("plum jam", 50, 20), member=True)
    expect(basket.total(), 1900 + 900)  # 5% off the first line, 10% off the second


def check_receipt_lines(_artifact: Path, _start: Path) -> None:
    receipt = importlib.import_module("marketstall.receipt")
    plain = _basket(JAM, ("eggs", 35, 6))
    expect(
        receipt.render(plain).splitlines(),
        ["  2 x plum jam            6.00", "  6 x eggs                2.10", _total_row(810)],
    )
    shopper = _basket(EGGS, JAM)
    expect(
        receipt.render(shopper).splitlines(),
        [
            " 25 x eggs                5.00",
            "  discount  -0.50",
            "  2 x plum jam            6.00",
            _total_row(shopper.total()),  # what the total comes to is another check's matter
        ],
    )
    member = _basket(CHEESE, member=True)
    expect(
        receipt.render(member).splitlines(),
        ["  1 x cheese             10.00", "  discount  -0.50", _total_row(member.total())],
    )


def check_export_column(_artifact: Path, _start: Path) -> None:
    export = importlib.import_module("marketstall.export")
    columns = ["item", "quantity", "unit_cents", "amount_cents", "discount_cents"]
    expect(list(export.HEADER), columns)
    rows = [list(row) for row in export.rows(_basket(EGGS, JAM))]
    expect(rows, [["eggs", 25, 20, 500, 50], ["plum jam", 2, 300, 600, 0]])
    rows = [list(row) for row in export.rows(_basket(CHEESE, member=True))]
    expect(rows, [["cheese", 1, 1000, 1000, 50]])


def check_takings_paid(_artifact: Path, _start: Path) -> None:
    day = importlib.import_module("marketstall.day")
    shopper = _basket(EGGS, JAM)
    member = _basket(CHEESE, member=True)
    book = day.DayBook()
    book.record(shopper)
    book.record(member)
    expect(book.takings(), shopper.total() + member.total())


def check_old_function_gone(_artifact: Path, _start: Path) -> None:
    pricing = importlib.import_module("marketstall.pricing")
    expect(hasattr(pricing, "line_total"), False)
