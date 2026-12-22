"""Which of coven's hooks Codex will run, as `hooks/list` of its app-server reports them."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from coven.codex.app_server import app_server
from coven.codex.content import HOOKS
from coven.errors import CovenError

PLUGIN: Final = "coven@coven-native"
ARGV: Final = ("codex", "app-server", "--stdio")
TIMEOUT: Final = 30.0


@dataclass(frozen=True)
class ListedHook:
    key: str
    enabled: bool
    trust: str


@dataclass(frozen=True)
class HookState:
    hooks: Mapping[Path, tuple[ListedHook, ...]]  # per folder asked about


def expected_keys(package: Path) -> tuple[str, ...]:
    """The key Codex gives each hook of the packaged plugin."""
    events = json.loads((package / HOOKS).read_text(encoding="utf-8"))["hooks"]
    return tuple(
        f"{PLUGIN}:{HOOKS.as_posix()}:{_snake(event)}:{group_number}:{handler_number}"
        for event, groups in events.items()
        for group_number, group in enumerate(groups)
        for handler_number in range(len(group["hooks"]))
    )


def _snake(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def load(home: Path, folders: Sequence[Path]) -> HookState:
    """Ask the Codex of `home` which hooks a session started in each folder would have."""
    asked = tuple(dict.fromkeys(folders))
    env = {**os.environ, "CODEX_HOME": str(home)}
    with app_server(ARGV, cwd=home, env=env, timeout=TIMEOUT) as server:
        answer = server.call("hooks/list", {"cwds": [str(folder) for folder in asked]})
    listed = {
        _field(entry, "cwd", str): tuple(map(_hook, _records(entry, "hooks")))
        for entry in _records(answer, "data")
    }
    if unanswered := [str(folder) for folder in asked if str(folder) not in listed]:
        raise CovenError(f"codex app-server hooks/list did not answer for {unanswered[0]}")
    return HookState({folder: listed[str(folder)] for folder in asked})


def _hook(record: Mapping[str, object]) -> ListedHook:
    return ListedHook(
        _field(record, "key", str),
        _field(record, "enabled", bool),
        _field(record, "trustStatus", str),
    )


def _field[T](record: Mapping[str, object], name: str, kind: type[T]) -> T:
    value = record.get(name)
    if not isinstance(value, kind):
        raise CovenError(f"codex app-server hooks/list gave no usable `{name}`")
    return value


def _records(record: Mapping[str, object], name: str) -> list[dict[str, object]]:
    entries = _field(record, name, list)
    if not all(isinstance(entry, dict) for entry in entries):
        raise CovenError(f"codex app-server hooks/list gave no usable `{name}`")
    return entries


def problems(state: HookState, expected: Sequence[str]) -> list[str]:
    """Why a session would not run an expected hook, one line per reason."""
    found = (
        _problem(key, folder, hooks) for key in expected for folder, hooks in state.hooks.items()
    )
    return list(dict.fromkeys(line for line in found if line is not None))


def _problem(key: str, folder: Path, hooks: Sequence[ListedHook]) -> str | None:
    event = key.rsplit(":", 3)[1]
    hook = next((listed for listed in hooks if listed.key == key), None)
    if hook is None:
        return (
            f"{event}: Codex does not list this hook in {folder}; "
            "hooks or plugins are switched off there"
        )
    if not hook.enabled:
        return f"{event}: switched off in the Codex config"
    match hook.trust:
        case "trusted" | "managed":
            return None
        case "untrusted":
            return (
                f"{event}: not reviewed, so Codex skips it; "
                "open codex, run /hooks and review coven's hooks"
            )
        case "modified":
            return f"{event}: changed since you reviewed it; review it again with /hooks"
        case other:
            return f"{event}: unknown trust status '{other}'"
