"""Run the `codex` CLI in one Codex home, and read the JSON it answers with."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Final

from coven import safe_json
from coven.errors import CovenError
from coven.proc import run_reaped

TIMEOUT: Final = 30.0


def environment(home: Path) -> dict[str, str]:
    """This process's environment, with `home` as the Codex home."""
    return {**os.environ, "CODEX_HOME": str(home)}


def run(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """`codex <args>`. The caller reads the exit status and words a failure to start or end."""
    return run_reaped(["codex", *args], cwd=home, timeout=TIMEOUT, env=environment(home))


def as_type[T](raw: object, kind: type[T], problem: str) -> T:
    if not isinstance(raw, kind):
        raise CovenError(problem)
    return raw


def as_object(raw: object, context: str) -> dict[str, object]:
    entry = as_type(raw, dict, f"{context}: expected a JSON object")
    if any(not isinstance(key, str) for key in entry):
        raise CovenError(f"{context}: expected string keys")
    return entry


def parse_object(raw: str, context: str) -> dict[str, object]:
    try:
        return as_object(safe_json.loads(raw), context)
    except ValueError as error:
        raise CovenError(f"{context}: invalid JSON") from error


def as_objects(raw: object, field: str) -> list[dict[str, object]]:
    entries = as_type(raw, list, f"Codex {field}: expected a list")
    return [as_object(item, field) for item in entries]


def as_text(raw: object, context: str) -> str:
    problem = f"{context}: expected nonempty string"
    text = as_type(raw, str, problem)
    if not text or "\x00" in text:
        raise CovenError(problem)
    return text


def as_bool(raw: object, context: str) -> bool:
    return as_type(raw, bool, f"{context}: expected boolean")
