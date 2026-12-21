"""What a message costs, from the usage a transcript records, at the prices read on `READ_ON`.

Prices are US dollars per million tokens and are matched by a part of the model id. A model with
no price gives `None`, never a guess.
"""

from collections.abc import Mapping
from dataclasses import dataclass

READ_ON = "2026-12-21"
TOKENS_PER_PRICE = 1_000_000
LONG_CONTEXT_TOKENS = 100_000


@dataclass(frozen=True)
class Price:
    input: float
    cache_write_5m: float
    cache_write_1h: float
    cache_read: float
    output: float


PRICES = (
    ("opus-5-6", Price(4, 5, 8, 0.2, 20)),
    ("opus-5-5", Price(4, 5, 8, 0.2, 20)),
    ("sonnet-5-6", Price(2, 2.5, 4, 0.1, 10)),
    ("sonnet-5-5", Price(2, 2.5, 4, 0.1, 10)),
    ("opus-4-8", Price(5, 6.25, 10, 0.5, 25)),
)
HAIKU = "haiku"
HAIKU_PRICE = Price(0.1, 0.125, 0.2, 0.01, 0.5)
HAIKU_LONG_CONTEXT_PRICE = Price(0.5, 0.625, 1, 0.05, 2.5)


def _tokens(values: Mapping[str, object], key: str) -> int:
    value = values.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value


def context_tokens(usage: Mapping[str, object]) -> int:
    """The tokens the model read for this message: input, cache read and cache creation."""
    return sum(
        _tokens(usage, key)
        for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    )


def _price_of(model: str, usage: Mapping[str, object]) -> Price | None:
    if HAIKU in model:
        long_context = context_tokens(usage) > LONG_CONTEXT_TOKENS
        return HAIKU_LONG_CONTEXT_PRICE if long_context else HAIKU_PRICE
    return next((price for part, price in PRICES if part in model), None)


def _cache_writes(usage: Mapping[str, object]) -> tuple[int, int]:
    """The cache creation tokens as (5-minute, 1-hour): the 1-hour ones are named, the rest are 5-minute."""
    total = _tokens(usage, "cache_creation_input_tokens")
    created = usage.get("cache_creation")
    one_hour = _tokens(created, "ephemeral_1h_input_tokens") if isinstance(created, dict) else 0
    one_hour = min(one_hour, total)
    return total - one_hour, one_hour


def message_cost(model: str, usage: Mapping[str, object]) -> float | None:
    """The cost in USD of one message, or None when the model has no price."""
    price = _price_of(model, usage)
    if price is None:
        return None
    write_5m, write_1h = _cache_writes(usage)
    dollars = (
        _tokens(usage, "input_tokens") * price.input
        + write_5m * price.cache_write_5m
        + write_1h * price.cache_write_1h
        + _tokens(usage, "cache_read_input_tokens") * price.cache_read
        + _tokens(usage, "output_tokens") * price.output
    )
    return dollars / TOKENS_PER_PRICE
