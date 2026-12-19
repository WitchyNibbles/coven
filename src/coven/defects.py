"""The list of known defects, and what a production step must say about each open one.

`systems/defects.md` in the memory store holds one line per defect. A production step file names
every open defect on the systems it touches in a `defects:` line, so a step that makes a known
defect worse, or leaves it alone on purpose, says so before `coven approve` writes any approval.
This module reads the list and the lines and decides; reading the store is `coven.approve`'s job.

Every message that quotes text from the list or the step quotes it as JSON with escapes, so a
control character in that text cannot reach the terminal.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from coven.errors import CovenError

LIST = "systems/defects.md"
BYTE_ORDER_MARK = "\ufeff"
FRONT_MATTER_FENCE = "---"
FIELD_COUNT = 6
BULLET = "- "
IDENT = r"D[1-9][0-9]*"
IDENT_PATTERN = re.compile(IDENT)
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
TASK_PATTERN = re.compile(r"[^\s/]+/[^\s/]+")
# A line that has to be a defect line, so a malformed one is an error and never skipped: it starts,
# after any spaces, with a bullet (a marker and a space or the line end, so a rule `---` or bold
# text `**x**` stays prose) or with a `D` and a digit; or it holds an id as a whole word (`-D1`,
# `1. D1`, `> - D1`, `**D1**`, `d1`) and a `|`.
DEFECT_START = re.compile(r"\s*(?:[-*+](?:\s|$)|[Dd][0-9])")
ID_WORD = re.compile(r"(?<![A-Za-z0-9_])[Dd][0-9]+(?![A-Za-z0-9_])")
# A second defect on a line is an id, a bar and a state word (open, accepted or fixed). More text
# follows it up to a bar (a date, a note, a typo), or the state, with a date at most, ends the
# line: a second defect cut off there. The text before the dash is not judged, since an append to a
# file with no final newline may follow a letter. No nesting of repeats, so the search is linear.
SECOND_DEFECT = re.compile(
    r"-\s*[Dd][0-9]+\s*\|\s*(?:open|accepted|fixed)\b"
    rf"(?:[^|]*\||(?:\s+{DATE_PATTERN.pattern})?\s*\Z)",
    re.IGNORECASE,
)
LONE_CARRIAGE_RETURN = re.compile(r"\r(?!\n)")
LIST_FORM = "- D<n> | open | <system>[, <system>] | <YYYY-MM-DD> | <project>/<task> | <what it is>"
NOTE = r"\((?P<note>.+)\)"
IDENTS = rf"(?P<idents>{IDENT}(?:\s*,\s*{IDENT})*)"
# One pattern per kind of `defects:` line, matched against the whole text after `defects:`.
FORMS = {
    "none": re.compile(rf"none\s*{NOTE}"),
    "fixes": re.compile(rf"fixes\s+{IDENTS}(?:\s*{NOTE})?"),
    "unrelated": re.compile(rf"unrelated\s+{IDENTS}\s*{NOTE}"),
    "accepted": re.compile(rf"accepted\s+{IDENTS}\s*\((?P<date>[^,()]+),(?P<task>[^,()]+)\)"),
}
STATEMENT_FORMS = (
    "'defects: none (<what you checked>)', 'defects: fixes D3, D7',"
    " 'defects: unrelated D4 (<why the step does not reach it>)' or"
    " 'defects: accepted D3, D7 (<YYYY-MM-DD>, <project>/<task>)'"
)
# The same forms as the `coven approve` help words them: `none` alone, the others together.
STEP_FORMS_HELP = (
    "either 'defects: none (<what you checked>)' alone, or 'defects: fixes D3, D7',"
    " 'defects: unrelated D4 (<why the step does not reach it>)' and 'defects: accepted D3, D7"
    " (<YYYY-MM-DD>, <project>/<task>)'"
)


@dataclass(frozen=True)
class Defect:
    """One line of the list. `state` is `open`, `accepted <date>`, `fixed` or `fixed <date>`."""

    ident: str
    state: str
    systems: tuple[str, ...]
    found: str
    task: str
    text: str

    @property
    def is_open(self) -> bool:
        return self.state == "open"

    @property
    def is_accepted(self) -> bool:
        return self.state.startswith("accepted ")


@dataclass(frozen=True)
class Statement:
    """One `defects:` line of a step file. `line` is the text after `defects:`, stripped."""

    kind: str
    idents: tuple[str, ...]
    line: str


def _quoted(text: str) -> str:
    return json.dumps(text, ensure_ascii=True)


def _real_date(text: str) -> bool:
    if DATE_PATTERN.fullmatch(text) is None:
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _state_is_known(state: str) -> bool:
    if state in ("open", "fixed"):
        return True
    word, _, day = state.partition(" ")
    return word in ("accepted", "fixed") and _real_date(day)


def _refusal(number: int, line: str, reason: str) -> CovenError:
    return CovenError(f"{LIST} line {number}: {reason}: {_quoted(line)}; write {LIST_FORM}")


def _is_defect_line(line: str) -> bool:
    return DEFECT_START.match(line) is not None or (
        "|" in line and ID_WORD.search(line) is not None
    )


def _body(lines: Sequence[str]) -> list[tuple[int, str]]:
    """The numbered lines after the front matter, with `\\r` taken off their ends."""
    start = 0
    if lines[0].rstrip() == FRONT_MATTER_FENCE:
        closing = next(
            (n for n, line in enumerate(lines[1:], 1) if line.rstrip() == FRONT_MATTER_FENCE), None
        )
        if closing is None:
            raise CovenError(
                f"{LIST}: the front matter is not closed: end it with a line holding only"
                f" {FRONT_MATTER_FENCE}"
            )
        start = closing + 1
    return [(n, line.removesuffix("\r")) for n, line in enumerate(lines[start:], start + 1)]


def _parse_defect(line: str, number: int) -> Defect:
    if not line.startswith(BULLET):
        raise _refusal(number, line, "a defect line starts with '- ' and no spaces before it")
    if SECOND_DEFECT.search(line, len(BULLET)) is not None:
        raise _refusal(number, line, "two defects share the line: give each defect its own line")
    fields = [field.strip() for field in line.removeprefix(BULLET).split("|", FIELD_COUNT - 1)]
    if len(fields) != FIELD_COUNT:
        raise _refusal(number, line, f"a defect line has {FIELD_COUNT} fields separated by '|'")
    if "" in fields:
        raise _refusal(number, line, "a field is empty")
    ident, state, systems, found, task, text = fields
    if IDENT_PATTERN.fullmatch(ident) is None:
        raise _refusal(number, line, "the id is D and a number from 1")
    if not _state_is_known(state):
        raise _refusal(number, line, "the state is open, accepted <date>, fixed or fixed <date>")
    names = tuple(name.strip() for name in systems.split(","))
    if "" in names:
        raise _refusal(number, line, "a system name is empty")
    if not _real_date(found):
        raise _refusal(number, line, "the date is not a real YYYY-MM-DD one")
    if TASK_PATTERN.fullmatch(task) is None:
        raise _refusal(number, line, "the task is <project>/<task>")
    return Defect(ident, state, names, found, task, text)


def parse_list(text: str) -> dict[str, Defect]:
    """The defects of the list text, by id; CovenError naming the line for one it cannot read.

    Lines split on "\\n" only (one trailing "\\r" goes). The front matter and the prose between the
    defect lines are skipped; a line that begins like a defect (see DEFECT_START) must be one.
    """
    text = text.removeprefix(BYTE_ORDER_MARK)
    lone = LONE_CARRIAGE_RETURN.search(text)
    if lone is not None:
        raise CovenError(
            f"{LIST} line {text.count('\n', 0, lone.start()) + 1}: a carriage return that is"
            " not part of a \\r\\n line end, so its lines cannot be told apart: use \\n or"
            " \\r\\n line ends"
        )
    lines = text.split("\n")
    listed: dict[str, Defect] = {}
    first_line: dict[str, int] = {}
    for number, line in _body(lines):
        if not _is_defect_line(line):
            continue
        defect = _parse_defect(line, number)
        if defect.ident in listed:
            raise CovenError(
                f"{LIST} line {number}: {defect.ident} is already listed on line"
                f" {first_line[defect.ident]}: give each defect its own id"
            )
        listed[defect.ident] = defect
        first_line[defect.ident] = number
    return listed


def _statement_fits(kind: str, found: re.Match[str]) -> bool:
    if kind == "accepted":
        return _real_date(found["date"].strip()) and bool(
            TASK_PATTERN.fullmatch(found["task"].strip())
        )
    note = found.groupdict().get("note")
    return note is None or bool(note.strip())


def parse_statement(text: str) -> Statement:
    """The statement in the text after `defects:`; CovenError when it is none of the four forms."""
    line = text.strip()
    if not line.isprintable():
        raise CovenError(
            f"cannot read the 'defects:' line {_quoted(line)}: it holds a control or invisible"
            " character; write plain text"
        )
    for kind, pattern in FORMS.items():
        found = pattern.fullmatch(line)
        if found is not None and _statement_fits(kind, found):
            idents = found.groupdict().get("idents") or ""
            return Statement(
                kind, tuple(ident.strip() for ident in idents.split(",") if ident), line
            )
    raise CovenError(f"cannot read the 'defects:' line {_quoted(line)}: write {STATEMENT_FORMS}")


def _number(ident: str) -> int:
    return int(ident[1:])


def _on_systems(defect: Defect, systems: Collection[str]) -> bool:
    return any(name in systems for name in defect.systems)


def _open_on(listed: Mapping[str, Defect], systems: Collection[str]) -> list[str]:
    found = [d.ident for d in listed.values() if d.is_open and _on_systems(d, systems)]
    return sorted(found, key=_number)


def _what_to_write(ident: str) -> str:
    return (
        f"for each write 'defects: fixes {ident}', 'defects: unrelated {ident} (<why the step does"
        f" not reach it>)' or 'defects: accepted {ident} (<YYYY-MM-DD>, <project>/<task>)'"
    )


def _named(statements: Sequence[Statement]) -> Iterator[str]:
    return (ident for statement in statements for ident in statement.idents)


def _refuse_structure(statements: Sequence[Statement], listed: Mapping[str, Defect]) -> None:
    if len(statements) > 1 and any(s.kind == "none" for s in statements):
        raise CovenError(
            "'defects: none' must be the only 'defects:' line: remove it, or remove the others"
        )
    seen: set[str] = set()
    for ident in _named(statements):
        if ident in seen:
            raise CovenError(
                f"{ident} is named twice in the 'defects:' lines: name each defect once"
            )
        seen.add(ident)
        if ident not in listed:
            raise CovenError(
                f"{ident} is not on {LIST}: name only ids of that list, and add the defect there"
                " first"
            )


def compare(
    statements: Sequence[Statement], listed: Mapping[str, Defect], systems: Collection[str]
) -> None:
    """CovenError unless the statements say something about every open defect on `systems`.

    Defects on other systems and ones that are not open may be named and are never required.
    """
    required = _open_on(listed, systems)
    if not statements:
        if not required:
            raise CovenError(
                "the step file has no 'defects:' line: add 'defects: none (<what you checked>)'"
            )
        raise CovenError(
            f"the step file has no 'defects:' line, and these are open on the systems of this step:"
            f" {', '.join(required)}: {_what_to_write(required[0])}"
        )
    _refuse_structure(statements, listed)
    if any(statement.kind == "none" for statement in statements):
        if required:
            raise CovenError(
                f"'defects: none' is not true, these are open on the systems of this step:"
                f" {', '.join(required)}: {_what_to_write(required[0])}"
            )
        return
    named = set(_named(statements))
    missing = [ident for ident in required if ident not in named]
    if missing:
        raise CovenError(
            f"open defects on the systems of this step that no 'defects:' line names:"
            f" {', '.join(missing)}: {_what_to_write(missing[0])}"
        )


def unmatched(listed: Mapping[str, Defect], systems: Collection[str]) -> dict[str, list[str]]:
    """Each open defect with the names among its systems that no target has, in the list's order."""
    found = {
        d.ident: [name for name in d.systems if name not in systems]
        for d in listed.values()
        if d.is_open
    }
    return {ident: names for ident, names in found.items() if names}


def accepted_unnamed(
    statements: Sequence[Statement], listed: Mapping[str, Defect], systems: Collection[str]
) -> list[str]:
    """The ids of the accepted defects on `systems` that no statement names."""
    named = set(_named(statements))
    found = [
        d.ident
        for d in listed.values()
        if d.is_accepted and _on_systems(d, systems) and d.ident not in named
    ]
    return sorted(found, key=_number)


def refuse_misspelled(listed: Mapping[str, Defect], guard_systems: Collection[str]) -> None:
    """CovenError for an open defect whose system differs from a guard.json system only in case.

    That is a typo, not a system without a target: the defect would never be asked about.
    """
    by_folded: dict[str, list[str]] = {}
    for name in sorted(guard_systems):
        by_folded.setdefault(name.casefold(), []).append(name)
    for defect in listed.values():
        if not defect.is_open:
            continue
        for name in defect.systems:
            if name in guard_systems:
                continue
            spellings = by_folded.get(name.casefold(), [])
            if spellings:
                raise CovenError(
                    f"{defect.ident} names the system {_quoted(name)}, but guard.json has"
                    f" {', '.join(_quoted(s) for s in spellings)}: write the name as guard.json does"
                    f" in {LIST}"
                )
