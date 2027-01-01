"""The tool calls of the local Claude Code transcripts as events, one JSON line each, for

    python3 bench/usage_events.py [--projects DIR] | coven improve import --dataset claude -

The projects folder defaults to `${CLAUDE_CONFIG_DIR:-~/.claude}/projects`.

A line holds numbers, times, words from fixed lists and hashes of names: no text of a transcript, no
path and no project name. The hashes have no key, because a later run has to print the same ones:
who guesses a name can check the guess. So the lines are for the pipe and not for keeping; the store
hashes them again with its own key.

The two tables below say what a command does and why a hook refused. They look for words, so they
are wrong now and then: a command that only prints `; git log` counts as `git`.

A changed table gives old calls another op or cause, and the store takes each of them for a conflict. A
change in `what_it_does` of `usage_commands.py` does the same. After either, run `coven improve clear`
and import again. That also deletes the events whose transcripts are gone: they do not come back.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from usage_commands import Does, what_it_does
from usage_report import QUESTION, default_projects
from usage_transcripts import (
    INTERRUPTED,
    REFUSAL,
    SUBAGENTS_FOLDER,
    as_object,
    blocks,
    read_record,
    timestamp,
)

# Every pattern here takes time in line with the length of the text: what repeats is bounded, or
# begins at a word that it cannot run over again.

# Where a command of a shell text starts. Not after a pipe: `make | tail` does not read a file.
START = (
    r"(?:\A|[;&(\n]|\|\|)[ \t]*"
    r"(?:(?:do|then|else|until|while|if|!|time|timeout[ \t]+[\w.]+)[ \t]+){0,3}"
)
INLINE_SCRIPT = re.compile(
    r"\b(?:python[\d.]*|node|perl|ruby)(?:[ \t]+-[A-Za-z]{1,20}){0,4}"
    r"[ \t]+(?:-[ \t\n]|<<|-[A-Za-z]{0,9}[ce]\b)"
)


def _runs(programs: str) -> re.Pattern[str]:
    return re.compile(rf"{START}(?:{programs})(?![\w.-])")


# The op of a shell command that is no check: the first whose marks are all in the text, else `other`.
SCRIPT_MARKS = (
    (
        "aggregate",
        (
            INLINE_SCRIPT,
            re.compile(r"json", re.IGNORECASE),
            re.compile(r"\b(?:sum|len|Counter|count|reduce)\b|\+="),
        ),
    ),
    (
        "walk",
        (INLINE_SCRIPT, re.compile(r"\b(?:walk|r?glob|iterdir|scandir|listdir|readdir)\b")),
    ),
    ("network", (_runs(r"curl|wget|ssh|scp|sftp|rsync|nc|ping"),)),
    ("wait", (re.compile(rf"{_runs(r'sleep|wait|tail[ \t]+-\w{0,9}[fF]').pattern}|--watch\b"),)),
    ("github", (_runs("gh"),)),
    ("git", (_runs("git"),)),
    ("search", (_runs(r"rg|[ef]?grep|find|fd"),)),
    ("read", (_runs(r"cat|head|tail|sed|awk|jq|less|ls|wc|stat|file|tree|diff"),)),
)
# Why coven's hooks refused: the first whose words are in the message, else `other`.
# tests/test_usage_events.py holds them to what the hooks print.
CAUSE_WORDS = (
    ("production", re.compile(r"' is production(?: and '|; this exact step needs)")),
    ("approval", re.compile(r"; this exact step needs the user's approval")),
    ("protected_place", re.compile(r"session cannot (?:write to|run coven) ")),
    ("session_start", re.compile(r"session cannot (?:start|change) ")),
    ("secret", re.compile(r"' is blocked \((?:secrets|proc)")),
    ("push_or_merge", re.compile(r"a PM may not run this\.|Nothing on this line ran\.")),
    (
        "unreadable",
        re.compile(
            r"could not (?:parse|check) |cannot read |internal error|the check took too long"
            r"| failed \(exit |no earlier committed version|is missing from the committed store"
            r"|with a host that is not written|' is blocked \(|this python3 is too old to "
        ),
    ),
)
# coven's hook by its own prefix, or by its file: a hook that crashed prints no prefix.
HOOK = re.compile(
    r"\bcoven (prod-guard|pm-permissions|deny-secrets): "
    r"|/hooks/(prod_guard|pm_permissions|deny_secrets)(?:_gate)?\.py\b"
)
# The plugin's version is the folder above `hooks` where Claude Code installs it. Unconfirmed: a
# refusal may name the hook as `${CLAUDE_PLUGIN_ROOT}/hooks/…`, and then the revision is null.
VERSION = re.compile(r"/([0-9]{1,4}(?:\.[0-9]{1,4}){1,3})/hooks/")
# A refusal says which hook and why at its start.
REFUSAL_HEAD = 4_000

# Only the end of `COVEN_CHECK`: with its free start, a search reads a long word again from each letter.
CHECK_MODE = re.compile(r"(?:\.coven|standard)/check\.py[\"']?\s+(fast|full)\b")
# How the result of a call starts that the person turned down, and the field that says a command went
# on in the background. Unconfirmed: nobody has looked at a real transcript for them yet. If they are
# wrong, such a call counts as `fail` or `ok` and not as `unknown`.
TURNED_DOWN = ("The user doesn't want to proceed with this tool use", INTERRUPTED)
BACKGROUND_ID = "backgroundTaskId"
# The folder of a worktree that Claude Code or a person made inside the project's own folder.
WORKTREE = re.compile(r"--(?:claude-)?worktrees-")
LONGEST = timedelta(days=30)  # what the form of an event allows


@dataclass(frozen=True, slots=True)
class _Outcome:
    """What an event says of its call. The defaults are for a result that does not tell."""

    kind: str
    op: str
    result: str = "unknown"
    cause: str | None = None
    revision: str | None = None
    ended: datetime | None = None


@dataclass(slots=True)
class _Call:
    id: str
    at: datetime | None
    in_background: bool
    outcome: _Outcome | None  # None: a tool that gives no event, unless a hook refuses it
    has_result: bool = False


def _tell(what: str) -> None:
    """One fixed line on standard error: no name, no path and not the system's own text."""
    print(f"usage_events: {what}", file=sys.stderr)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _first_text(content: object) -> str:
    """The text of a tool result: a string, or its first text block."""
    if isinstance(content, str):
        return content
    texts = (block.get("text") for block in blocks(content))
    return next((text for text in texts if isinstance(text, str)), "")


def _hash(what: str, name: str) -> str:
    # A path may hold bytes, and JSON a half character, that UTF-8 has no form for.
    return hashlib.sha256(f"{what}\0{name}".encode("utf-8", "surrogatepass")).hexdigest()[:32]


def _command(text: str) -> _Outcome:
    if what_it_does(text) is Does.CHECK:
        mode = CHECK_MODE.search(text)
        return _Outcome("check", f"owner_{mode[1]}" if mode else "tests")
    found = (op for op, marks in SCRIPT_MARKS if all(mark.search(text) for mark in marks))
    return _Outcome("script", next(found, "other"))


def _started(tool: str, tool_input: Mapping[str, object]) -> _Outcome | None:
    """The event of a call before its result is known; None for a tool that gives none."""
    match tool:
        case "Bash":
            return _command(_text(tool_input.get("command")))
        case "AskUserQuestion":
            return _Outcome("question", "user")
        # A project manager's message starts with its kind; `QUESTION` further on is talk about one.
        case "SendMessage" if _text(tool_input.get("message")).lstrip().startswith(QUESTION):
            return _Outcome("question", "gm")
        case _:
            return None


def _refusal(text: str, ended: datetime | None) -> _Outcome:
    head = text[:REFUSAL_HEAD]
    hook = HOOK.search(head)
    if hook is None:
        return _Outcome("guard", "other_hook", "refuse", "other", ended=ended)
    op = (hook[1] or hook[2]).replace("-", "_")
    cause = next((cause for cause, words in CAUSE_WORDS if words.search(head)), "other")
    version = VERSION.search(head)
    return _Outcome("guard", op, "refuse", cause, version[1] if version else None, ended)


def _ended(
    call: _Call, block: Mapping[str, object], details: Mapping[str, object], at: datetime | None
) -> _Outcome | None:
    """The event of a call with its result `block`; `details` is what Claude Code adds to it."""
    failed = block.get("is_error") is True
    text = _first_text(block.get("content"))
    if failed and REFUSAL.match(text):
        return _refusal(text, at)
    started = call.outcome
    if started is None or call.in_background or details.get(BACKGROUND_ID):
        return started
    if failed and text.startswith(TURNED_DOWN):
        return started
    if started.kind == "question":
        answered = started.op == "user" and bool(details.get("answers"))
        return _Outcome("question", "user", "answered", ended=at) if answered else started
    return _Outcome(started.kind, started.op, "fail" if failed else "ok", ended=at)


def _new_call(
    message_id: str, block: Mapping[str, object], at: datetime | None
) -> tuple[str, _Call] | None:
    call_id, tool = block.get("id"), block.get("name")
    if not isinstance(call_id, str) or not isinstance(tool, str):
        return None
    tool_input = as_object(block.get("input"))
    in_background = tool_input.get("run_in_background") is True
    ident = _hash("call", f"{message_id}\0{call_id}")
    return call_id, _Call(ident, at, in_background, _started(tool, tool_input))


def _records(path: Path) -> Iterator[dict[str, object]]:
    """The records of a transcript. A line that is none (torn, or still being written) is passed
    over; a file that cannot be read is cut there, and standard error says so."""
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                record = read_record(line)
                if record is not None:
                    yield record
    except OSError:
        _tell("a transcript could not be read to its end")


def _calls(path: Path) -> list[_Call]:
    """The calls that have a result. Until then nobody knows whether a call is a script or a
    refusal, and the store takes one id with two kinds for a conflict: a later run finds it."""
    calls: dict[str, _Call] = {}
    for record in _records(path):
        at = timestamp(record.get("timestamp"))
        message = as_object(record.get("message"))
        message_id = message.get("id")
        for block in blocks(message.get("content")):
            kind = block.get("type")
            if kind == "tool_use" and isinstance(message_id, str):
                new = _new_call(message_id, block, at)
                if new is not None:
                    calls.setdefault(*new)
            elif kind == "tool_result":
                call = calls.get(_text(block.get("tool_use_id")))
                if call is not None and not call.has_result:
                    details = as_object(record.get("toolUseResult"))
                    call.outcome = _ended(call, block, details, at)
                    call.has_result = True
    return [call for call in calls.values() if call.has_result]


def _milliseconds(start: datetime | None, end: datetime | None) -> int | None:
    """None when one of the two is not known, or when they cannot belong to one call."""
    if start is None or end is None or not timedelta(0) <= end - start <= LONGEST:
        return None
    return (end - start) // timedelta(milliseconds=1)


def _project_and_session(path: Path, projects: Path) -> tuple[str, str]:
    """`<project>/<session>.jsonl`; a subagent's is `<project>/<session>/subagents/<agent>.jsonl`."""
    *folders, name = path.relative_to(projects).with_suffix("").parts
    project = WORKTREE.split(folders[0], maxsplit=1)[0] if folders else ""
    if SUBAGENTS_FOLDER in folders[2:]:
        name = folders[folders.index(SUBAGENTS_FOLDER, 2) - 1]
    return project, name


def _transcripts(projects: Path) -> Iterator[Path]:
    """Every transcript. `rglob` would pass over a locked folder without a word."""
    walk = os.walk(projects, onerror=lambda _error: _tell("a folder could not be read"))
    for folder, _folders, names in walk:
        yield from (Path(folder, name) for name in names if name.endswith(".jsonl"))


def _first_time(path: Path) -> datetime:
    """When the transcript began; the end of time when it does not say."""
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                record = read_record(line)
                moment = timestamp(record.get("timestamp")) if record else None
                if moment is not None:
                    return moment
    except OSError:
        pass  # `_records` meets the same error on this file and says so
    return datetime.max.replace(tzinfo=UTC)


def events(projects: Path) -> Iterator[dict[str, object]]:
    """An event for each tool call with a result under `projects`, by the first time in its transcript.

    A resumed session copies its history, and a copied call keeps its id. The store leaves a copy
    with the session it met first. That is the original one only when the resumed transcript begins
    with a later time. When the copy keeps the first time of the history, the two tie and the file's
    name decides, so the call may count for the resumed session.
    """
    started = {path: _first_time(path) for path in _transcripts(projects)}
    for path in sorted(started, key=lambda path: (started[path], str(path))):
        project, session = _project_and_session(path, projects)
        for call in _calls(path):
            outcome = call.outcome
            if outcome is None:
                continue
            yield {
                "v": 1,
                "id": call.id,
                "project": _hash("project", project),
                "session": _hash("session", session),
                "task": None,
                "at": call.at.isoformat() if call.at else None,
                "engine": "claude",
                "revision": outcome.revision,
                "kind": outcome.kind,
                "op": outcome.op,
                "cause": outcome.cause,
                "result": outcome.result,
                "duration_ms": _milliseconds(call.at, outcome.ended),
                "label": None,
            }


def _found(given: Path | None) -> Path | None:
    """The projects folder, or None when there is none that can be looked at."""
    try:
        projects = given or default_projects()
        return projects if projects.is_dir() else None
    # Before Python 3.14 `is_dir` raises for a folder behind a locked one; the second is of a user
    # without a home.
    except (OSError, RuntimeError):
        return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="usage_events", description="Print the tool calls of the transcripts as events."
    )
    parser.add_argument("--projects", type=Path, help="transcripts folder")
    projects = _found(parser.parse_args(argv).projects)
    if projects is None:
        _tell("projects folder not found, so no transcript was read")
        return 2
    try:
        for event in events(projects):
            print(json.dumps(event))
        sys.stdout.flush()
    except OSError as error:  # of the output: `events` meets its own
        # What is still in the buffer has to go somewhere, or Python tries again at its exit and
        # prints a traceback.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        if not isinstance(error, BrokenPipeError):  # that is a reader that stopped (`| head`)
            _tell("the events cannot be written")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
