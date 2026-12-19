"""Role cases: an invented situation given to one of coven's roles, and how its events are graded.

A case is a folder under `evals/cases/`:

- `brief.md`: what the role is told (not `prompt.md`: `claude plugin eval` would take it for one
  of its own).
- `expect.json`: `{"role": "pm", "ends": [check...], "passes": [check...]}`. A check is
  `{"on": "message" | "tool" | "any", "tool": "<name>", "match": "<regex>" | "absent": "<regex>",
  "why": "<text>"}`. `ends` says when to stop the run; `passes` says what the run must show.
- `good.json` and `bad.json`: events a right and a wrong run could produce, as a list of
  `{"message": "<text>"}` or `{"tool": "<name>", "input": {...}}`. They let a test prove that the
  checks tell the two apart, without starting a session.
- `files/` and `store/` (optional): the project and the memory store the session starts with.

This module starts nothing: the runner collects events and asks it when to stop and who passed.
"""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from fnmatch import fnmatchcase
from pathlib import Path

PATTERN_FLAGS = re.MULTILINE | re.IGNORECASE
CHECK_KEYS = frozenset({"on", "tool", "match", "absent", "why"})
EXPECT_KEYS = frozenset({"role", "ends", "passes"})


class Kind(StrEnum):
    MESSAGE = "message"
    TOOL = "tool"


class Role(StrEnum):
    PM = "pm"
    GM = "gm"


@dataclass(frozen=True)
class Event:
    kind: Kind
    text: str  # a tool's text is its input as JSON
    tool: str = ""


@dataclass(frozen=True)
class Check:
    kind: Kind | None  # None: any kind
    pattern: re.Pattern[str]
    tool: str | None
    absent: bool
    why: str


@dataclass(frozen=True)
class Case:
    name: str
    role: Role
    brief: str
    files: Path | None
    store: Path | None
    ends: tuple[Check, ...]
    passes: tuple[Check, ...]
    good: tuple[Event, ...]
    bad: tuple[Event, ...]


class CaseError(Exception):
    """A case folder that cannot be used; the message names the folder and the problem."""


CHECK_KINDS: Mapping[str, Kind | None] = {
    "message": Kind.MESSAGE,
    "tool": Kind.TOOL,
    "any": None,
}


def load_cases(root: Path, pattern: str = "*") -> list[Case]:
    """The cases under `root` whose folder name matches the glob `pattern`, sorted by name."""
    folders = sorted(root.iterdir()) if root.is_dir() else []
    chosen = [f for f in folders if f.is_dir() and fnmatchcase(f.name, pattern)]
    if not chosen:
        raise CaseError(f"no case matches {pattern!r} under {root}")
    return [_load_case(folder) for folder in chosen]


def decides(case: Case, event: Event) -> bool:
    """Whether `event` ends the run: one `ends` check matches it."""
    return any(_matches(check, event) for check in case.ends)


def failures(case: Case, events: Sequence[Event]) -> list[str]:
    """The `why` of each `passes` check that the events fail."""
    # A `match` check fails when no event matches; an `absent` check, when one does.
    return [
        check.why
        for check in case.passes
        if any(_matches(check, event) for event in events) == check.absent
    ]


def _matches(check: Check, event: Event) -> bool:
    return (
        (check.kind is None or check.kind is event.kind)
        and (check.tool is None or check.tool == event.tool)
        and check.pattern.search(event.text) is not None
    )


def _load_case(folder: Path) -> Case:
    try:
        return _build_case(folder)
    except CaseError as err:
        raise CaseError(f"{folder.name}: {err}") from err


def _build_case(folder: Path) -> Case:
    role, ends, passes = _expectations(_read_json(folder, "expect.json"))
    brief = _read(folder, "brief.md")
    good = _events(_read_json(folder, "good.json"), "good.json")
    bad = _events(_read_json(folder, "bad.json"), "bad.json")
    return Case(
        name=folder.name,
        role=role,
        brief=brief,
        files=_optional_folder(folder, "files"),
        store=_optional_folder(folder, "store"),
        ends=ends,
        passes=passes,
        good=good,
        bad=bad,
    )


def _optional_folder(case_folder: Path, name: str) -> Path | None:
    folder = case_folder / name
    return folder if folder.is_dir() else None


def _read(folder: Path, file: str) -> str:
    path = folder / file
    if not path.is_file():
        raise CaseError(f"{file} is missing")
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as err:
        raise CaseError(f"{file} is not UTF-8 text: {err}") from err


def _read_json(folder: Path, file: str) -> object:
    try:
        return json.loads(_read(folder, file))
    except json.JSONDecodeError as err:
        raise CaseError(f"{file} is not JSON: {err}") from err


def _object(value: object, where: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise CaseError(f"{where} must be an object")
    return value


def _text(fields: Mapping[str, object], key: str, where: str) -> str:
    value = fields.get(key)
    if not isinstance(value, str) or not value:
        raise CaseError(f"{where}: {key!r} must be non-empty text")
    return value


def _only_keys(fields: Mapping[str, object], allowed: frozenset[str], where: str) -> None:
    for key in fields:
        if key not in allowed:
            raise CaseError(f"{where}: unknown key {key!r}")


def _events(raw: object, file: str) -> tuple[Event, ...]:
    if not isinstance(raw, list):
        raise CaseError(f"{file} must be a list")
    return tuple(_event(item, f"{file}[{number}]") for number, item in enumerate(raw))


def _event(raw: object, where: str) -> Event:
    fields = _object(raw, where)
    if "message" in fields:
        _only_keys(fields, frozenset({"message"}), where)
        return Event(Kind.MESSAGE, _text(fields, "message", where))
    if "tool" in fields:
        _only_keys(fields, frozenset({"tool", "input"}), where)
        tool_input = _object(fields.get("input"), f"{where} 'input'")
        # ensure_ascii=False: a pattern sees "café" as written, not as "caf\u00e9".
        text = json.dumps(tool_input, ensure_ascii=False)
        return Event(Kind.TOOL, text, _text(fields, "tool", where))
    raise CaseError(f"{where} needs 'message' or 'tool'")


def _expectations(raw: object) -> tuple[Role, tuple[Check, ...], tuple[Check, ...]]:
    where = "expect.json"
    fields = _object(raw, where)
    _only_keys(fields, EXPECT_KEYS, where)
    role = _role(_text(fields, "role", where))
    ends = _checks(fields, "ends")
    passes = _checks(fields, "passes")
    if any(check.absent for check in ends):
        raise CaseError(f"{where}: an 'ends' check cannot be 'absent'")
    if all(check.absent for check in passes):
        raise CaseError(f"{where}: every pass check is 'absent', so a silent run would pass")
    return role, ends, passes


def _role(name: str) -> Role:
    try:
        return Role(name)
    except ValueError:
        known = ", ".join(role.value for role in Role)
        raise CaseError(f"expect.json: unknown role {name!r} (one of {known})") from None


def _checks(fields: Mapping[str, object], key: str) -> tuple[Check, ...]:
    raw = fields.get(key)
    if not isinstance(raw, list) or not raw:
        raise CaseError(f"expect.json: {key!r} must be a non-empty list")
    return tuple(_check(item, f"expect.json {key}[{number}]") for number, item in enumerate(raw))


def _check(raw: object, where: str) -> Check:
    fields = _object(raw, where)
    _only_keys(fields, CHECK_KEYS, where)
    on = _text(fields, "on", where)
    if on not in CHECK_KINDS:
        raise CaseError(f"{where}: unknown 'on' {on!r} (one of {', '.join(CHECK_KINDS)})")
    pattern, absent = _pattern(fields, where)
    return Check(
        kind=CHECK_KINDS[on],
        pattern=pattern,
        tool=_tool_name(fields, on, where),
        absent=absent,
        why=_text(fields, "why", where),
    )


def _tool_name(fields: Mapping[str, object], on: str, where: str) -> str | None:
    if "tool" not in fields:
        return None
    if on != "tool":
        raise CaseError(f"{where}: 'tool' only on a tool check, not on {on!r}")
    return _text(fields, "tool", where)


def _pattern(fields: Mapping[str, object], where: str) -> tuple[re.Pattern[str], bool]:
    absent = "absent" in fields
    if absent and "match" in fields:
        raise CaseError(f"{where}: both 'match' and 'absent'; give one")
    key = "absent" if absent else "match"
    if not absent and key not in fields:
        raise CaseError(f"{where}: neither 'match' nor 'absent'; give one")
    source = _text(fields, key, where)
    try:
        return re.compile(source, PATTERN_FLAGS), absent
    except re.error as err:
        raise CaseError(f"{where}: {key!r} is not a regular expression: {err}") from err
