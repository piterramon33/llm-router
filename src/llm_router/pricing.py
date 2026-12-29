"""Turn recorded token usage into dollars.

Adapted from rageval/pricing.py (rag-evaluation-dashboard, MIT). Cost is always computed from
the ``usage`` the provider returned and the model that actually served the request, never
from a length estimate. A model missing from the table costs ``None`` (unknown), not zero, so
an unpriced run cannot look free.

Prices are first-party Claude API list prices in USD per million tokens, copied from
https://platform.claude.com/docs/en/about-claude/pricing on the date below. Nothing here is
from memory. Add or override models with a JSON file named by ``LLM_ROUTER_PRICES``::

    {"gemini-x": {"input": 0.3, "output": 2.5, "cache_read": 0.03, "cache_write": 0.3}}
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path

PRICES_CHECKED_ON = "2026-12-29"
PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float  # 5-minute cache write
    # Haiku 5.5 bills a whole request at higher prices when its prompt exceeds a threshold.
    long_prompt_threshold: int | None = None
    long_prompt: Price | None = None


_HAIKU_5_5_LONG = Price(input=0.50, output=2.50, cache_read=0.05, cache_write=0.625)

LIST_PRICES: dict[str, Price] = {
    "claude-haiku-5-5": Price(
        input=0.10, output=0.50, cache_read=0.01, cache_write=0.125,
        long_prompt_threshold=100_000, long_prompt=_HAIKU_5_5_LONG,
    ),
    "claude-sonnet-5-6": Price(input=2.00, output=10.00, cache_read=0.10, cache_write=2.50),
    "claude-opus-5-6": Price(input=4.00, output=20.00, cache_read=0.20, cache_write=5.00),
}

# The offline fake client's models carry the real tiers' prices, so simulated runs show
# realistic cost ratios. Their results are labelled simulated everywhere they appear.
FAKE_PRICES: dict[str, Price] = {
    "fake-cheap": LIST_PRICES["claude-haiku-5-5"],
    "fake-strong": LIST_PRICES["claude-sonnet-5-6"],
    "fake-judge": LIST_PRICES["claude-opus-5-6"],
}


def prices() -> dict[str, Price]:
    table = {**LIST_PRICES, **FAKE_PRICES}
    override = os.environ.get("LLM_ROUTER_PRICES")
    if override:
        for model, entry in json.loads(Path(override).read_text(encoding="utf-8")).items():
            table[model] = Price(
                input=float(entry["input"]),
                output=float(entry["output"]),
                cache_read=float(entry.get("cache_read", entry["input"])),
                cache_write=float(entry.get("cache_write", entry["input"])),
            )
    return table


def prompt_tokens(usage: dict[str, int]) -> int:
    return (
        usage.get("input_tokens", 0)
        + usage.get("cache_read_input_tokens", 0)
        + usage.get("cache_creation_input_tokens", 0)
    )


def cost_usd(model: str | None, usage: dict[str, int] | None) -> float | None:
    """Dollar cost of one call. 0.0 when nothing was billed; None when the model is unpriced."""
    if not usage:
        return 0.0
    price = prices().get(model or "")
    if price is None:
        return None
    if price.long_prompt and price.long_prompt_threshold is not None:
        if prompt_tokens(usage) > price.long_prompt_threshold:
            price = price.long_prompt
    return (
        usage.get("input_tokens", 0) * price.input
        + usage.get("output_tokens", 0) * price.output
        + usage.get("cache_read_input_tokens", 0) * price.cache_read
        + usage.get("cache_creation_input_tokens", 0) * price.cache_write
    ) / 1_000_000


# Conservative characters per token for the worst-case estimate. Real English text runs at
# roughly 3-4 characters per token on current Claude tokenizers; 2 overestimates on purpose.
_CHARS_PER_TOKEN_FLOOR = 2.0


def worst_case_usd(model: str, prompt_chars: int, max_tokens: int) -> float | None:
    """An upper bound on one call's cost, used to reserve budget before the call is made:
    every prompt token billed as a cache write, every allowed output token generated."""
    price = prices().get(model)
    if price is None:
        return None
    prompt = math.ceil(prompt_chars / _CHARS_PER_TOKEN_FLOOR) + 64
    if price.long_prompt and price.long_prompt_threshold is not None:
        if prompt > price.long_prompt_threshold:
            price = price.long_prompt
    write = max(price.cache_write, price.input)
    return (prompt * write + max_tokens * price.output) / 1_000_000
