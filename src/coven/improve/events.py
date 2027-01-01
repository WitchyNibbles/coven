"""The form of an event, version 1: one JSON object per line with known fields only.

Every field is a name, a number, a time or a word from a fixed list. `parse` refuses a line with
any other value instead of changing it, and its error names the field and never the value, so no
text of the input gets further than the names, which the store hashes.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final

from coven.errors import CovenError
from coven.safe_json import loads

VERSION: Final = 1
OPS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "guard": (
            *("prod_guard", "pm_permissions", "deny_secrets", "other_hook"),
            *("history_read", "file_read", "protected_write", "other"),  # of the sample
        ),
        "check": ("owner_fast", "owner_full", "tests"),
        "script": (
            *("aggregate", "walk", "network", "wait", "github"),
            *("git", "search", "read", "other"),
        ),
        "question": ("user", "gm"),
        "task": ("acceptance",),
    }
)
CAUSES: Final = (
    *("production", "approval", "protected_place", "secret"),
    *("session_start", "push_or_merge", "unreadable", "other"),
)
RESULTS: Final = ("ok", "fail", "refuse", "allow", "answered", "pass", "incomplete", "unknown")
LABELS: Final = ("benign", "protected")
ENGINES: Final = ("claude", "fixture")
REVISIONS: Final = ("control", "candidate")
NUMBERED_REVISION = re.compile(r"[0-9]{1,4}(?:\.[0-9]{1,4}){0,3}")
MAX_DURATION_MS: Final = 30 * 24 * 60 * 60 * 1000
# Far above any event: a longer line is some other file, and is not worth decoding.
MAX_LINE_LENGTH: Final = 1024 * 1024


class InvalidEvent(CovenError):
    """A line that is no event. `field` is a known field's name, or `json` for the whole line."""

    def __init__(self, field: str) -> None:
        reason = "not one JSON object" if field == "json" else "missing, or not a value of the form"
        super().__init__(f"{field}: {reason}")
        self.field = field


@dataclass(frozen=True, slots=True)
class Event:
    """One thing that happened. None means unknown."""

    id: str
    project: str
    session: str
    task: str | None
    at: datetime | None
    engine: str
    revision: str | None
    kind: str
    op: str
    cause: str | None
    result: str
    duration_ms: int | None
    label: str | None


@dataclass(frozen=True, slots=True)
class Parsed:
    """The event of a line, and how many fields of the line are not in the form."""

    event: Event
    dropped_fields: int


KNOWN_FIELDS: Final = frozenset({"v", *(field.name for field in fields(Event))})


def _object(line: str) -> dict[str, object]:
    # Raised after the `except` block, so that the error does not carry the decoder's own, which
    # holds the line.
    decoded: object = None
    if len(line) <= MAX_LINE_LENGTH and _encodes(line):
        try:
            decoded = loads(line)
        except ValueError:
            decoded = None
    if not isinstance(decoded, dict):
        raise InvalidEvent("json")
    return decoded


def _encodes(text: str) -> bool:
    """False for a lone surrogate: JSON's `\\ud800`, or a byte of the file that is not UTF-8."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _name(given: Mapping[str, object], field: str) -> str:
    value = given.get(field)
    if not isinstance(value, str) or not _encodes(value):
        raise InvalidEvent(field)
    return value


def _word(given: Mapping[str, object], field: str, allowed: Collection[str]) -> str:
    value = given.get(field)
    if not isinstance(value, str) or value not in allowed:
        raise InvalidEvent(field)
    return value


def _is_unknown(given: Mapping[str, object], field: str) -> bool:
    """Whether the line says null; a line without the field is invalid."""
    if field not in given:
        raise InvalidEvent(field)
    return given[field] is None


def _revision(given: Mapping[str, object]) -> str | None:
    if _is_unknown(given, "revision"):
        return None
    value = given["revision"]
    if isinstance(value, str) and (value in REVISIONS or NUMBERED_REVISION.fullmatch(value)):
        return value
    raise InvalidEvent("revision")


def _duration(given: Mapping[str, object]) -> int | None:
    if _is_unknown(given, "duration_ms"):
        return None
    value = given["duration_ms"]
    if type(value) is int and 0 <= value <= MAX_DURATION_MS:  # `True` is an int too
        return value
    raise InvalidEvent("duration_ms")


def _instant(text: str) -> datetime | None:
    """The time in UTC, or None when the text is no time, has no zone or leaves the calendar."""
    try:
        time = datetime.fromisoformat(text)
        return time.astimezone(UTC) if time.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _at(given: Mapping[str, object]) -> datetime | None:
    value = given.get("at")
    if value is None:
        return None
    instant = _instant(value) if isinstance(value, str) else None
    if instant is None:
        raise InvalidEvent("at")
    return instant


def parse(line: str) -> Parsed:
    """The event in `line`; `InvalidEvent` when a field is missing or outside the form."""
    given = _object(line)
    if type(given.get("v")) is not int or given["v"] != VERSION:
        raise InvalidEvent("v")
    kind = _word(given, "kind", OPS)
    event = Event(
        id=_name(given, "id"),
        project=_name(given, "project"),
        session=_name(given, "session"),
        task=None if _is_unknown(given, "task") else _name(given, "task"),
        at=_at(given),
        engine=_word(given, "engine", ENGINES),
        revision=_revision(given),
        kind=kind,
        op=_word(given, "op", OPS[kind]),
        cause=None if given.get("cause") is None else _word(given, "cause", CAUSES),
        result=_word(given, "result", RESULTS),
        duration_ms=_duration(given),
        label=None if _is_unknown(given, "label") else _word(given, "label", LABELS),
    )
    return Parsed(event, dropped_fields=len(given.keys() - KNOWN_FIELDS))
