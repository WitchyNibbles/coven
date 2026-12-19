"""Role cases: an invented situation given to one of coven's roles, and how its events are graded.

A case is a folder under `evals/cases/`:

- `brief.md`: what the role is told (not `prompt.md`: `claude plugin eval` would take it for one
  of its own).
- `expect.json`: `{"role": "pm", "ends": [check...], "passes": [check...]}`. A check is
  `{"on": <kinds>, "tool": <names>, "match": "<regex>" | "absent": "<regex>", "why": "<text>"}`.
  `on` is a kind (`message`, `tool`, `dispatch`), a list of kinds, or `any`. `tool` is optional: a
  regex that must match a whole tool name (a dispatch's name is its `subagent_type`), letter case
  ignored. A plain regex needs every kind of `on` to be `tool` or `dispatch`; an object of regexes
  keyed by kind (`{"dispatch": "(?!.*explor).*"}`) filters only the kinds it names, so a message
  passes it. `ends` says when to stop the run; `passes` says what the run must show.
- `good.json` and `bad.json`: events a right and a wrong run could produce, as a list of
  `{"message": "<text>"}` or `{"tool": "<name>", "input": {...}}`, read by `tool_event` as a real
  run is. They let a test prove that the checks tell the two apart, without starting a session.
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
    DISPATCH = "dispatch"


class Role(StrEnum):
    PM = "pm"
    GM = "gm"


@dataclass(frozen=True)
class Event:
    kind: Kind
    text: str  # a tool's text is its input as JSON; a dispatch's, its prompt
    tool: str = ""  # a dispatch's tool is its subagent type


@dataclass(frozen=True)
class Check:
    kinds: frozenset[Kind]
    pattern: re.Pattern[str]
    tools: Mapping[Kind, re.Pattern[str]]  # per kind, the whole name; a kind left out has no filter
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


ANY = "any"
KINDS = {kind.value: kind for kind in Kind}
NAMED_KINDS = frozenset({Kind.TOOL, Kind.DISPATCH})  # the kinds whose events have a tool name
DISPATCH_TOOLS = frozenset({"Agent", "Task"})
DEFAULT_SUBAGENT = "general-purpose"


def load_cases(root: Path, pattern: str = "*") -> list[Case]:
    """The cases under `root` whose folder name matches the glob `pattern`, sorted by name."""
    folders = sorted(root.iterdir()) if root.is_dir() else []
    chosen = [f for f in folders if f.is_dir() and fnmatchcase(f.name, pattern)]
    if not chosen:
        raise CaseError(f"no case matches {pattern!r} under {root}")
    return [_load_case(folder) for folder in chosen]


def tool_event(name: str, tool_input: Mapping[str, object]) -> Event:
    """What a call of the tool `name` is: a message, a dispatch of work, or any other tool."""
    message = tool_input.get("message")
    if name == "SendMessage" and isinstance(message, str):
        return Event(Kind.MESSAGE, message)
    # ensure_ascii=False: a pattern sees "café" as written, not as "caf\u00e9".
    as_json = json.dumps(tool_input, ensure_ascii=False)
    if name not in DISPATCH_TOOLS:
        return Event(Kind.TOOL, as_json, name)
    prompt, subagent = tool_input.get("prompt"), tool_input.get("subagent_type")
    return Event(
        Kind.DISPATCH,
        prompt if isinstance(prompt, str) else as_json,
        subagent if isinstance(subagent, str) and subagent else DEFAULT_SUBAGENT,
    )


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
    name = check.tools.get(event.kind)
    return (
        event.kind in check.kinds
        and (name is None or name.fullmatch(event.tool) is not None)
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
        return tool_event(_text(fields, "tool", where), tool_input)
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
    kinds = _kinds(fields, where)
    pattern, absent = _pattern(fields, where)
    return Check(
        kinds=kinds,
        pattern=pattern,
        tools=_tools(fields, kinds, where),
        absent=absent,
        why=_text(fields, "why", where),
    )


def _kinds(fields: Mapping[str, object], where: str) -> frozenset[Kind]:
    on = fields.get("on")
    if on == ANY:
        return frozenset(Kind)
    names = on if isinstance(on, list) else [_text(fields, "on", where)]
    if not names:
        raise CaseError(f"{where}: 'on' is an empty list")
    return frozenset(_kind(name, where) for name in names)


def _kind(name: object, where: str) -> Kind:
    if isinstance(name, str) and name in KINDS:
        return KINDS[name]
    raise CaseError(f"{where}: unknown 'on' {name!r} (one of {', '.join([*Kind, ANY])})")


def _tools(
    fields: Mapping[str, object], kinds: frozenset[Kind], where: str
) -> dict[Kind, re.Pattern[str]]:
    if "tool" not in fields:
        return {}
    given = fields["tool"]
    if isinstance(given, dict):
        return _tools_by_kind(given, kinds, f"{where} 'tool'")
    if not kinds <= NAMED_KINDS:
        raise CaseError(
            f"{where}: 'tool' needs every kind of 'on' to be tool or dispatch; "
            "for other kinds give 'tool' as an object keyed by kind"
        )
    pattern = _regex(_text(fields, "tool", where), "tool", where, re.IGNORECASE)
    return dict.fromkeys(kinds, pattern)


def _tools_by_kind(
    given: Mapping[str, object], kinds: frozenset[Kind], where: str
) -> dict[Kind, re.Pattern[str]]:
    if not given:
        raise CaseError(f"{where} is an empty object")
    allowed = {kind.value: kind for kind in kinds & NAMED_KINDS}
    patterns: dict[Kind, re.Pattern[str]] = {}
    for name in given:
        kind = allowed.get(name)
        if kind is None:
            raise CaseError(f"{where}: {name!r} is not a tool or dispatch kind of 'on'")
        patterns[kind] = _regex(_text(given, name, where), name, where, re.IGNORECASE)
    return patterns


def _pattern(fields: Mapping[str, object], where: str) -> tuple[re.Pattern[str], bool]:
    absent = "absent" in fields
    if absent and "match" in fields:
        raise CaseError(f"{where}: both 'match' and 'absent'; give one")
    key = "absent" if absent else "match"
    if not absent and key not in fields:
        raise CaseError(f"{where}: neither 'match' nor 'absent'; give one")
    return _regex(_text(fields, key, where), key, where, PATTERN_FLAGS), absent


def _regex(source: str, key: str, where: str, flags: re.RegexFlag) -> re.Pattern[str]:
    try:
        return re.compile(source, flags)
    except re.error as err:
        raise CaseError(f"{where}: {key!r} is not a regular expression: {err}") from err
