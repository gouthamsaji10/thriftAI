"""Anthropic price table and per-request cost calculation.

Prices are USD per million tokens, taken from
https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-15).
Update PRICES when Anthropic changes them; everything else follows from the table.

Rules applied (all from that page):
- 5-minute cache writes cost 1.25x the input rate, 1-hour cache writes 2x.
- Cache reads cost the model's cache-read multiplier (0.1x on most models).
- Fast mode replaces the base input/output rates; cache multipliers still apply on top.
- Claude Haiku 5.5 charges higher rates when the whole prompt (input + cache reads +
  cache writes) is over 100,000 tokens.
- US-only inference (inference_geo "us") multiplies every token category by 1.1.
- Web search costs $10 per 1,000 searches on top of tokens.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from thrift_ai.usage import Usage

MILLION = Decimal(1_000_000)
CACHE_WRITE_5M_MULTIPLIER = Decimal("1.25")
CACHE_WRITE_1H_MULTIPLIER = Decimal("2")
US_GEO_MULTIPLIER = Decimal("1.1")
WEB_SEARCH_PER_REQUEST = Decimal("0.01")


@dataclass(frozen=True)
class ModelPrice:
    input: Decimal
    output: Decimal
    cache_read_multiplier: Decimal = Decimal("0.1")
    fast_input: Decimal | None = None
    fast_output: Decimal | None = None
    long_prompt_threshold: int | None = None
    long_input: Decimal | None = None
    long_output: Decimal | None = None


def _p(inp: str, out: str, **kw: object) -> ModelPrice:
    return ModelPrice(input=Decimal(inp), output=Decimal(out), **kw)  # type: ignore[arg-type]


PRICES: dict[str, ModelPrice] = {
    "claude-fable-5-2": _p("8", "40", cache_read_multiplier=Decimal("0.025"),
                           fast_input=Decimal("16"), fast_output=Decimal("80")),
    "claude-fable-5-1": _p("10", "50", cache_read_multiplier=Decimal("0.025")),
    "claude-fable-5": _p("10", "50"),
    "claude-opus-5-5": _p("4", "20", cache_read_multiplier=Decimal("0.05"),
                          fast_input=Decimal("8"), fast_output=Decimal("40")),
    "claude-opus-5": _p("5", "25", fast_input=Decimal("10"), fast_output=Decimal("50")),
    "claude-opus-4-8": _p("5", "25"),
    "claude-opus-4-7": _p("5", "25"),
    "claude-opus-4-6": _p("5", "25"),
    "claude-opus-4-5": _p("5", "25"),
    "claude-sonnet-5-5": _p("2", "10", cache_read_multiplier=Decimal("0.05")),
    "claude-sonnet-5": _p("2", "10"),
    "claude-sonnet-4-6": _p("3", "15"),
    "claude-haiku-5-5": _p("0.10", "0.50", long_prompt_threshold=100_000,
                           long_input=Decimal("0.50"), long_output=Decimal("2.50")),
    "claude-haiku-4-5": _p("1", "5"),
}


def find_price(model: str | None) -> ModelPrice | None:
    """Exact match first, then the longest known id the model name starts with
    (so a dated id like claude-haiku-4-5-20251001 still prices correctly)."""
    if not model:
        return None
    if model in PRICES:
        return PRICES[model]
    matches = [name for name in PRICES if model.startswith(name + "-")]
    return PRICES[max(matches, key=len)] if matches else None


def calculate_cost(model: str | None, usage: Usage) -> Decimal | None:
    """Cost of one request in USD, or None if the model isn't in the price table."""
    price = find_price(model)
    if price is None:
        return None

    input_rate, output_rate = price.input, price.output
    if usage.speed == "fast" and price.fast_input is not None and price.fast_output is not None:
        input_rate, output_rate = price.fast_input, price.fast_output
    elif (
        price.long_prompt_threshold is not None
        and usage.prompt_tokens > price.long_prompt_threshold
        and price.long_input is not None
        and price.long_output is not None
    ):
        input_rate, output_rate = price.long_input, price.long_output

    token_cost = (
        usage.input_tokens * input_rate
        + usage.cache_write_5m_tokens * input_rate * CACHE_WRITE_5M_MULTIPLIER
        + usage.cache_write_1h_tokens * input_rate * CACHE_WRITE_1H_MULTIPLIER
        + usage.cache_read_tokens * input_rate * price.cache_read_multiplier
        + usage.output_tokens * output_rate
    ) / MILLION

    if usage.inference_geo == "us":
        token_cost *= US_GEO_MULTIPLIER

    return token_cost + usage.web_search_requests * WEB_SEARCH_PER_REQUEST
