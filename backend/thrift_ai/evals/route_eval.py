"""How well does the router pick task types? Run against the labelled test set.

  python -m thrift_ai.evals.route_eval              # rules only: free, instant
  python -m thrift_ai.evals.route_eval --judge      # also ask Haiku about the unsure ones
                                                    # (uses THRIFT_ANTHROPIC_* settings; real
                                                    #  API calls cost a fraction of a cent each)

Reports how often the rules are confident, how often they're right when confident,
and an estimate of cost compared with sending everything to Opus.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import httpx

from thrift_ai.config import get_settings
from thrift_ai.pricing import calculate_cost
from thrift_ai.routing.catalog import BUILTIN_BY_SLUG, BUILTIN_TASK_TYPES, DEFAULT_MODEL, OPUS
from thrift_ai.routing.detector import detect
from thrift_ai.routing.judge import TaskTypeInfo, ask_judge
from thrift_ai.usage import Usage

def _default_testset() -> Path:
    # Run from the backend folder (or /app in Docker), or straight from the source tree.
    here = Path.cwd() / "evals" / "routing_testset.jsonl"
    return here if here.exists() else Path(__file__).resolve().parents[2] / "evals" / "routing_testset.jsonl"

NEW = "new"   # label for tasks that fit none of the built-in types

# Rough answer lengths per task type, for the cost estimate only.
OUTPUT_TOKENS = {
    "coding": 600, "reasoning": 500, "analysis": 800, "summarization": 250, "writing": 350,
    "chat": 150, "web-research": 300, "extraction": 200, "classification": 20,
    "translation": 60, "short-qa": 40, NEW: 500,
}
JUDGE_USAGE = Usage(input_tokens=900, output_tokens=60)   # typical size of one Haiku check


def _request(text: str) -> dict:
    return {"model": OPUS, "max_tokens": 1000, "messages": [{"role": "user", "content": text}]}


def _usage(item: dict) -> Usage:
    return Usage(input_tokens=len(item["text"]) // 4 + 20, output_tokens=OUTPUT_TOKENS[item["expected"]])


async def run(testset: Path, use_judge: bool) -> None:
    items = [json.loads(line) for line in testset.read_text().splitlines() if line.strip()]
    settings = get_settings()
    known = [TaskTypeInfo(t.slug, t.name, t.description) for t in BUILTIN_TASK_TYPES]

    per_type: dict[str, Counter] = defaultdict(Counter)
    mistakes: list[str] = []
    cost_opus = cost_routed = Decimal(0)
    judge_right = judge_total = 0

    async with httpx.AsyncClient() as http:
        for item in items:
            expected = item["expected"]
            d = detect(_request(item["text"]))
            usage = _usage(item)
            cost_opus += calculate_cost(OPUS, usage)
            stats = per_type[expected]
            stats["total"] += 1

            if d.confident:
                chosen = d.task_type
                right = chosen == expected
                stats["confident_right" if right else "confident_wrong"] += 1
                if not right:
                    mistakes.append(f"  [{expected} -> {chosen}] {item['text'][:90]}")
            else:
                stats["unsure"] += 1
                chosen = expected if expected in BUILTIN_BY_SLUG else None   # assume Haiku gets it
                cost_routed += calculate_cost("claude-haiku-5-5", JUDGE_USAGE)
                if use_judge:
                    call = await ask_judge(
                        http, base_url=settings.anthropic_base_url, api_key=settings.anthropic_api_key,
                        model=settings.judge_model, timeout_seconds=settings.judge_timeout_seconds,
                        payload=_request(item["text"]), known=known, tag=None,
                    )
                    v = call.verdict
                    got = (v.task_type or NEW) if v else "error"
                    judge_total += 1
                    judge_right += got == expected
                    if got != expected:
                        mistakes.append(f"  [Haiku: {expected} -> {got}] {item['text'][:80]}")
                    chosen = v.task_type if v else None
            model = BUILTIN_BY_SLUG[chosen].model if chosen in BUILTIN_BY_SLUG else DEFAULT_MODEL
            cost_routed += calculate_cost(model, usage)

    builtin = {k: v for k, v in per_type.items() if k != NEW}
    confident = sum(s["confident_right"] + s["confident_wrong"] for s in builtin.values())
    right = sum(s["confident_right"] for s in builtin.values())
    total = sum(s["total"] for s in builtin.values())

    print(f"\nTest set: {len(items)} requests ({total} built-in task types, {per_type[NEW]['total']} new kinds)\n")
    print(f"{'task type':<16}{'total':>6}{'rules right':>13}{'rules wrong':>13}{'to Haiku':>10}")
    for slug in [t.slug for t in BUILTIN_TASK_TYPES] + [NEW]:
        s = per_type.get(slug)
        if s:
            print(f"{slug:<16}{s['total']:>6}{s['confident_right']:>13}{s['confident_wrong']:>13}{s['unsure']:>10}")

    print(f"\nRules were confident on {confident}/{total} built-in requests ({confident / total:.0%}),"
          f" and right on {right}/{confident} of those ({right / max(confident, 1):.0%}).")
    new = per_type[NEW]
    print(f"New kinds of task sent to Haiku to be named: {new['unsure']}/{new['total']}"
          f" (the rest were matched to an existing type).")
    if use_judge:
        print(f"Haiku check right on {judge_right}/{judge_total} of the requests it saw.")
    if mistakes:
        print("\nWhere it went wrong:")
        print("\n".join(mistakes))
    saving = cost_opus - cost_routed
    print(f"\nEstimated cost for this mix: always Opus ${cost_opus:.4f}, with Thrift routing ${cost_routed:.4f}"
          f" ({saving / cost_opus:.0%} less, Haiku checks included). Token counts are estimates.\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--testset", type=Path, default=None)
    parser.add_argument("--judge", action="store_true", help="ask Haiku about requests the rules are unsure of")
    args = parser.parse_args()
    asyncio.run(run(args.testset or _default_testset(), args.judge))


if __name__ == "__main__":
    main()
