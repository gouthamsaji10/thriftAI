"""Fast, free task detection with rules (well under a millisecond per request).

The detector scores every task type against the request text and reports the best
guess and whether it's confident. When it isn't, the router asks Haiku instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from thrift_ai.routing.catalog import BUILTIN_BY_SLUG, BUILTIN_TASK_TYPES

# How sure the rules must be before the router skips the Haiku check.
MIN_SCORE = 2.0          # the best task type needs at least this much evidence
MIN_LEAD_RATIO = 1.5     # and must beat the runner-up by this factor

SYSTEM_PROMPT_WEIGHT = 0.5   # the system prompt counts, but less than the user's own words
MAX_TEXT_CHARS = 20_000      # enough to classify; avoids slow regexes on huge documents
SERVER_SEARCH_TOOLS = ("web_search", "web_fetch")


@dataclass(frozen=True)
class KnownTaskType:
    """A task type as the detector sees it (built-in or discovered)."""

    slug: str
    keywords: tuple[str, ...] = ()


@dataclass(frozen=True)
class Detection:
    task_type: str | None           # best guess, or None when nothing matched at all
    score: float
    runner_up: str | None
    runner_up_score: float

    @property
    def confident(self) -> bool:
        if self.task_type is None or self.score < MIN_SCORE:
            return False
        return self.runner_up_score == 0 or self.score >= MIN_LEAD_RATIO * self.runner_up_score

    @property
    def has_signal(self) -> bool:
        return self.task_type is not None


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(str(block.get("text", "")))
                elif block.get("type") == "tool_result":
                    parts.append(_text_of(block.get("content")))
        return "\n".join(parts)
    return ""


def last_user_text(payload: dict[str, Any]) -> str:
    for message in reversed(payload.get("messages") or []):
        if isinstance(message, dict) and message.get("role") == "user":
            text = _text_of(message.get("content"))
            if text.strip():
                return text
    return ""


def system_text(payload: dict[str, Any]) -> str:
    return _text_of(payload.get("system"))


def _has_search_tool(payload: dict[str, Any]) -> bool:
    for tool in payload.get("tools") or []:
        if isinstance(tool, dict):
            kind = str(tool.get("type", "")) + " " + str(tool.get("name", ""))
            if any(name in kind for name in SERVER_SEARCH_TOOLS):
                return True
    return False


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    return re.compile(r"\b" + re.escape(keyword.lower()) + r"\b", re.IGNORECASE)


def detect(payload: dict[str, Any], discovered: Iterable[KnownTaskType] = ()) -> Detection:
    user = last_user_text(payload)[:MAX_TEXT_CHARS]
    system = system_text(payload)[:MAX_TEXT_CHARS]
    scores: dict[str, float] = {}

    for task in BUILTIN_TASK_TYPES:
        score = 0.0
        for signal in task.signals:
            if signal.pattern.search(user):
                score += signal.weight
            if system and signal.pattern.search(system):
                score += signal.weight * SYSTEM_PROMPT_WEIGHT
        if score:
            scores[task.slug] = score

    if _has_search_tool(payload):
        scores["web-research"] = scores.get("web-research", 0.0) + 2.5

    # Task types the router discovered at runtime: each keyword found adds evidence.
    for task in discovered:
        score = 0.0
        for keyword in task.keywords:
            pattern = _keyword_pattern(keyword)
            if pattern.search(user):
                score += 1.5
            elif system and pattern.search(system):
                score += 0.75
        if score:
            scores[task.slug] = scores.get(task.slug, 0.0) + score

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked:
        return Detection(None, 0.0, None, 0.0)
    best, best_score = ranked[0]
    runner_up, runner_score = ranked[1] if len(ranked) > 1 else (None, 0.0)
    return Detection(best, best_score, runner_up, runner_score)


def _normalise(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def task_type_from_tag(tag: str | None, discovered: Iterable[KnownTaskType] = ()) -> str | None:
    """Map an app's feature tag (like "code-review" or "Ticket Summary") to a task type.

    An exact task-type name wins; otherwise the longest matching alias does, so
    "research-report" means analysis rather than web research. Returns None when the
    tag doesn't say anything about the kind of task (like "checkout-page").
    """
    if not tag:
        return None
    norm = _normalise(tag)
    if not norm:
        return None
    discovered = list(discovered)
    if norm in BUILTIN_BY_SLUG or any(norm == d.slug for d in discovered):
        return norm

    best: tuple[int, str] | None = None
    for task in BUILTIN_TASK_TYPES:
        for alias in task.tag_aliases:
            if alias in norm and (best is None or len(alias) > best[0]):
                best = (len(alias), task.slug)
    for task in discovered:
        for keyword in (task.slug, *task.keywords):
            key = _normalise(keyword)
            if key and key in norm and (best is None or len(key) > best[0]):
                best = (len(key), task.slug)
    return best[1] if best else None
