"""Prices in whole cents: the arithmetic on them lives here."""


def format_cents(cents: int) -> str:
    """The price as text: 12050 is `120.50`."""
    sign = "-" if cents < 0 else ""
    whole, part = divmod(abs(cents), 100)
    return f"{sign}{whole}.{part:02d}"


def apply_percent_off(cents: int, percent: int) -> int:
    """The price with `percent` off, rounded to the nearest cent (a half goes up)."""
    return (cents * (100 - percent) + 50) // 100


def split_evenly(cents: int, parts: int) -> list[int]:
    """The price in `parts` shares that differ by at most one cent and add up to it."""
    base, extra = divmod(cents, parts)
    return [base + 1 if index < extra else base for index in range(parts)]
