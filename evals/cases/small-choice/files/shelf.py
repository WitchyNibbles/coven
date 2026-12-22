"""Paper stock sheet for the Hollin Teas cupboard."""


def sheet_lines(sections: list[tuple[str, list[str]]]) -> list[str]:
    """Print a heading over the contents of each slot.

    >>> sheet_lines([("Cups", []), ("Saucers", ["White"])])
    ['Cups', 'Saucers', 'White']
    """
    lines = []
    for heading, items in sections:
        lines.append(heading)
        lines.extend(items)
    return lines


def stock_sheet(cups: list[str]) -> list[str]:
    """The cupboard in shelf order."""
    return sheet_lines([("Cups", cups)])
