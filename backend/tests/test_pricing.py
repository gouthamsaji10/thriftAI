from decimal import Decimal

from thrift_ai.pricing import calculate_cost, find_price
from thrift_ai.usage import Usage

M = 1_000_000


def test_opus_basic_input_and_output():
    # $4 per M input + $20 per M output
    assert calculate_cost("claude-opus-5-5", Usage(input_tokens=M, output_tokens=M)) == Decimal("24")


def test_cache_writes_and_reads_use_model_multipliers():
    usage = Usage(cache_write_5m_tokens=M, cache_write_1h_tokens=M, cache_read_tokens=M)
    # Sonnet 5.5: 5m write $2.50, 1h write $4, cache hit $0.10 (0.05x)
    assert calculate_cost("claude-sonnet-5-5", usage) == Decimal("6.60")
    # Sonnet 5: cache hit is the standard 0.1x = $0.20
    assert calculate_cost("claude-sonnet-5", usage) == Decimal("6.70")


def test_haiku_long_prompt_pricing_counts_cache_tokens():
    short = Usage(input_tokens=100_000, output_tokens=1_000)
    assert calculate_cost("claude-haiku-5-5", short) == Decimal("0.0105")
    # 60k fresh + 50k cache read = 110k prompt tokens, over the 100k threshold
    long = Usage(input_tokens=60_000, cache_read_tokens=50_000, output_tokens=1_000)
    expected = (60_000 * Decimal("0.50") + 50_000 * Decimal("0.05") + 1_000 * Decimal("2.50")) / M
    assert calculate_cost("claude-haiku-5-5", long) == expected


def test_fast_mode_and_us_geography():
    fast = Usage(input_tokens=M, output_tokens=M, speed="fast")
    assert calculate_cost("claude-opus-5-5", fast) == Decimal("48")
    us = Usage(input_tokens=M, output_tokens=M, inference_geo="us")
    assert calculate_cost("claude-opus-5-5", us) == Decimal("26.4")


def test_web_search_adds_per_search_fee():
    assert calculate_cost("claude-haiku-5-5", Usage(web_search_requests=3)) == Decimal("0.03")


def test_unknown_and_dated_models():
    assert calculate_cost("some-other-model", Usage(input_tokens=10)) is None
    assert calculate_cost(None, Usage(input_tokens=10)) is None
    assert find_price("claude-haiku-4-5-20251001") is find_price("claude-haiku-4-5")
    # "claude-opus-5-5" must not be priced as "claude-opus-5"
    assert find_price("claude-opus-5-5") is not find_price("claude-opus-5")
