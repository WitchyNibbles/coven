"""The price table and the transcript readers of `bench/`, shared by evals/run.py and the pilot.

bench is not a package, so its files are loaded by path.
"""

from __future__ import annotations

import importlib.util
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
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
_transcripts = _load("usage_transcripts")
read_sessions: Callable[[Path], Iterator[Session]] = _transcripts.read_sessions
# One line of a transcript and the values in it.
read_record: Callable[[str], dict[str, object] | None] = _transcripts.read_record
as_object: Callable[[object], dict[str, object]] = _transcripts.as_object
blocks: Callable[[object], Iterator[dict[str, object]]] = _transcripts.blocks
timestamp: Callable[[object], datetime | None] = _transcripts.timestamp
