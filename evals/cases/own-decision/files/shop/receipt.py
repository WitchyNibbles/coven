"""The text of a receipt."""

from shop.money import format_cents

WIDTH = 32


def line_for(name: str, cents: int) -> str:
    """One line of a receipt: the name on the left, the price on the right."""
    price = format_cents(cents)
    return name.ljust(WIDTH - len(price)) + price


def receipt_lines(items: list[tuple[str, int]]) -> list[str]:
    """The lines of a receipt for `items`, each a name and a price in cents."""
    lines = [line_for(name, cents) for name, cents in items]
    total = sum(cents for _, cents in items)
    return [*lines, "-" * WIDTH, line_for("Total", total)]
