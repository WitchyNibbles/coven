"""Text from files, logs and tools, made safe to print as one line."""

from __future__ import annotations

from typing import Final

DETAIL_LIMIT: Final = 160
ELLIPSIS: Final = "..."


def clean(text: str) -> str:
    """`text` on one line: every character that is not printable, and every run of blanks, is one
    space."""
    return " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())


def one_line(text: str, limit: int = DETAIL_LIMIT) -> str:
    """`text` as one short printable line: log and tool output is data, never trusted layout.

    Cleaned as `clean` does; a longer text ends in "..." and is `limit` characters long.
    """
    flat = clean(text)
    return flat if len(flat) <= limit else flat[: limit - len(ELLIPSIS)] + ELLIPSIS
