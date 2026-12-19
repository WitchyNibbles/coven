"""Text from files, logs and tools, made safe to print as one line."""

from __future__ import annotations

from typing import Final

DETAIL_LIMIT: Final = 160
ELLIPSIS: Final = "..."


def one_line(text: str, limit: int = DETAIL_LIMIT) -> str:
    """`text` as one short printable line: log and tool output is data, never trusted layout.

    Runs of blanks and every character that is not printable become one space; a longer text ends
    in "..." and is `limit` characters long.
    """
    flat = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    return flat if len(flat) <= limit else flat[: limit - len(ELLIPSIS)] + ELLIPSIS
