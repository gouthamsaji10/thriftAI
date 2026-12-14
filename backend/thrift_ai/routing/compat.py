"""Making a request valid for the model the router picked.

Apps write requests for the model they asked for. Newer models reject some settings,
so before switching models the router either adjusts the request safely or, when that
would change what the app asked for, keeps the original model.

Rules from Anthropic's model docs (checked 2026-12-15) for the three routing targets
(Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5):
- temperature / top_p / top_k: rejected with non-default values -> removed
- thinking with budget_tokens: rejected -> switched to adaptive thinking
- thinking disabled: rejected on Sonnet 5.5 and Opus 5.5 -> removed (adaptive default)
- forced tool_choice ("any" or a named tool): rejected on Sonnet 5.5 and Opus 5.5
  -> can't be adjusted without changing behaviour, so the model isn't switched
- assistant prefill (last message from the assistant): rejected -> model isn't switched
- speed "fast": only Opus 5.5 offers it -> removed elsewhere
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from thrift_ai.routing.catalog import HAIKU, OPUS, SONNET

SAMPLING_PARAMS = ("temperature", "top_p", "top_k")
NO_DISABLED_THINKING = {SONNET, OPUS}
NO_FORCED_TOOL_CHOICE = {SONNET, OPUS}
FAST_MODE_MODELS = {OPUS}
ROUTING_TARGETS = {HAIKU, SONNET, OPUS}


class Incompatible(Exception):
    """The request can't be moved to the target model without changing its meaning."""


@dataclass
class Adapted:
    payload: dict[str, Any]
    notes: list[str] = field(default_factory=list)


def adapt(payload: dict[str, Any], target: str) -> Adapted:
    """Return a copy of the request that `target` will accept, or raise Incompatible."""
    if target not in ROUTING_TARGETS:
        raise Incompatible(f"{target} isn't a routing target")

    messages = payload.get("messages") or []
    if messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "assistant":
        raise Incompatible("the request pre-fills the start of the answer, which newer models don't support")

    tool_choice = payload.get("tool_choice")
    if (
        target in NO_FORCED_TOOL_CHOICE
        and isinstance(tool_choice, dict)
        and tool_choice.get("type") in ("any", "tool")
    ):
        raise Incompatible(f"the request forces a tool call, which {target} doesn't support")

    out = copy.deepcopy(payload)
    out["model"] = target
    notes: list[str] = []

    removed = [p for p in SAMPLING_PARAMS if p in out]
    for p in removed:
        del out[p]
    if removed:
        notes.append(f"removed {', '.join(removed)}")

    thinking = out.get("thinking")
    if isinstance(thinking, dict):
        kind = thinking.get("type")
        if kind == "enabled":
            out["thinking"] = {"type": "adaptive"}
            notes.append("switched fixed thinking budget to adaptive thinking")
        elif kind == "disabled" and target in NO_DISABLED_THINKING:
            del out["thinking"]
            effort = (out.get("output_config") or {}).get("effort")
            if effort is None:
                out.setdefault("output_config", {})["effort"] = "low"
                notes.append("thinking can't be turned off on this model; used low effort instead")
            else:
                notes.append("thinking can't be turned off on this model; kept the requested effort")

    if out.get("speed") == "fast" and target not in FAST_MODE_MODELS:
        del out["speed"]
        notes.append("fast mode isn't available on this model")

    return Adapted(out, notes)
