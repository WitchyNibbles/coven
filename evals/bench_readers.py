"""The price table and the transcript reader of `bench/`, shared by evals/run.py and the pilot.

bench is not a package, so its files are loaded by path.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import Protocol

BENCH = Path(__file__).resolve().parents[1] / "bench"


class Message(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def model(self) -> str: ...
    @property
    def usage(self) -> Mapping[str, object]: ...


class Session(Protocol):
    @property
    def role(self) -> str: ...
    @property
    def messages(self) -> Sequence[Message]: ...
    @property
    def unread_lines(self) -> int: ...


def _load(name: str) -> ModuleType:
    path = BENCH / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"coven_eval_{name}", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"bench_readers.py: cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_prices = _load("prices")
message_cost: Callable[[str, Mapping[str, object]], float | None] = _prices.message_cost
context_tokens: Callable[[Mapping[str, object]], int] = _prices.context_tokens
read_sessions: Callable[[Path], Iterator[Session]] = _load("usage_transcripts").read_sessions
