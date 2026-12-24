"""Which hooks Codex will run and what else decides about a call, as its app-server reports it."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from coven.codex import managed, runner
from coven.codex.app_server import app_server
from coven.codex.content import HOOKS
from coven.errors import CovenError

PLUGIN: Final = "coven@coven-native"
ARGV: Final = ("codex", "app-server", "--stdio")
LIST: Final = "hooks/list"
REQUIREMENTS: Final = "configRequirements/read"
CONFIG: Final = "config/read"
RUNS: Final = ("trusted", "managed")  # the trust of a hook that Codex does run


@dataclass(frozen=True)
class ListedHook:
    key: str
    enabled: bool
    trust: str


@dataclass(frozen=True)
class HookState:
    hooks: Mapping[Path, tuple[ListedHook, ...]]  # per folder asked about, like the two below
    requirements: Mapping[str, object] | None  # of the machine's file; None without one
    rewriters: Mapping[Path, tuple[str, ...]]  # keys of the hooks that can change a call
    variables: Mapping[Path, tuple[str, ...]]  # names Codex sets for commands, never their values


def expected_keys(package: Path, script: str = "") -> tuple[str, ...]:
    """The key Codex gives each hook of the packaged plugin, or each whose command names `script`."""
    events = json.loads((package / HOOKS).read_text(encoding="utf-8"))["hooks"]
    return tuple(
        f"{PLUGIN}:{HOOKS.as_posix()}:{_snake(event)}:{group_number}:{handler_number}"
        for event, groups in events.items()
        for group_number, group in enumerate(groups)
        for handler_number, handler in enumerate(group["hooks"])
        if not script or script in handler["command"]
    )


def _snake(event: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", event).lower()


def load(home: Path, folders: Sequence[Path]) -> HookState:
    """Ask the Codex of `home` what a session started in each folder would have."""
    asked = tuple(dict.fromkeys(folders))
    env = runner.environment(home)
    with app_server(ARGV, cwd=home, env=env, timeout=runner.TIMEOUT) as server:
        answer = server.call(LIST, {"cwds": [str(folder) for folder in asked]})
        limits = server.call(REQUIREMENTS)
        configs = {folder: server.call(CONFIG, {"cwd": str(folder)}) for folder in asked}
    listed = {
        _field(entry, "cwd", str): _records(entry, "hooks") for entry in _records(answer, "data")
    }
    if unanswered := [str(folder) for folder in asked if str(folder) not in listed]:
        raise CovenError(f"codex app-server hooks/list did not answer for {unanswered[0]}")
    records = {folder: listed[str(folder)] for folder in asked}
    return HookState(
        hooks={folder: tuple(map(_hook, found)) for folder, found in records.items()},
        requirements=_optional(limits, "requirements", REQUIREMENTS),
        rewriters={
            folder: tuple(_hook(record).key for record in found if _can_rewrite(record))
            for folder, found in records.items()
        },
        variables={folder: _variable_names(config) for folder, config in configs.items()},
    )


def _can_rewrite(record: Mapping[str, object]) -> bool:
    """Whether a hook that is not coven's runs before a call: what it returns replaces the call
    that coven's guard judged."""
    hook = _hook(record)
    if _field(record, "eventName", str) != "preToolUse":
        return False
    from_coven = hook.key.startswith(f"{PLUGIN}:") or (
        hook.trust == "managed" and record.get("command") == managed.COMMAND
    )
    return hook.enabled and hook.trust in RUNS and not from_coven


def _variable_names(answer: Mapping[str, object]) -> tuple[str, ...]:
    config = _field(answer, "config", dict, CONFIG)
    policy = _field(config, "shell_environment_policy", dict, CONFIG)
    return tuple(sorted(_optional(policy, "set", CONFIG) or {}))


def _hook(record: Mapping[str, object]) -> ListedHook:
    return ListedHook(
        _field(record, "key", str),
        _field(record, "enabled", bool),
        _field(record, "trustStatus", str),
    )


def _field[T](record: Mapping[str, object], name: str, kind: type[T], method: str = LIST) -> T:
    return runner.as_type(record.get(name), kind, _unusable(name, method))


def _optional(record: Mapping[str, object], name: str, method: str) -> dict[str, object] | None:
    """An object, or None where Codex answers null. An answer without the field is no answer."""
    if name in record and record[name] is None:
        return None
    return _field(record, name, dict, method)


def _unusable(name: str, method: str = LIST) -> str:
    return f"codex app-server {method} gave no usable `{name}`"


def _records(record: Mapping[str, object], name: str) -> list[dict[str, object]]:
    entries = _field(record, name, list)
    return [runner.as_type(entry, dict, _unusable(name)) for entry in entries]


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
            "hooks or plugins are switched off there, or Codex could not load it"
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
