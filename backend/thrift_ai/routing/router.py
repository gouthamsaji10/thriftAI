"""Decides which model each request goes to.

Order of decisions:
0. A used-up budget set to "switch to cheaper models" -> Haiku (beats everything below)
1. Routing switched off           -> the model the app asked for
2. Project lock on                -> the locked model, always
3. Follow-up turn in a conversation -> the model the conversation is already on
   (moves up a tier if the new message is clearly a harder task; never moves down)
4. Otherwise detect the task type:
   - the rules and the app's feature tag agree           -> use it (double-checked)
   - only one of them has an answer and the rules are sure -> use it
   - they disagree, or the rules aren't sure             -> ask Haiku
   - Haiku says it's a new kind of task                  -> create it, pick a model from
     its difficulty, and tell the CTO
   - Haiku can't be reached                              -> best guess, else Sonnet
5. Look up the task type's model, and make the request valid for it. If that would change
   what the app asked for (like a forced tool call), keep the app's model instead.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from thrift_ai.config import Settings
from thrift_ai.db import Database
from thrift_ai.models import ConversationRoute, ProjectSettings, RouterEvent, TaskType, utcnow
from thrift_ai.routing import compat
from thrift_ai.routing.catalog import (
    BUILTIN_TASK_TYPES,
    DEFAULT_MODEL,
    DIFFICULTY_TO_MODEL,
    UNKNOWN_TASK,
    tier_of,
)
from thrift_ai.routing.detector import KnownTaskType, detect, task_type_from_tag
from thrift_ai.routing.judge import JudgeCall, TaskTypeInfo, ask_judge

SHORT_NAMES = {"claude-haiku-5-5": "Haiku", "claude-sonnet-5-5": "Sonnet", "claude-opus-5-5": "Opus"}
TASK_TYPE_CACHE_SECONDS = 5.0


def short_name(model: str | None) -> str:
    return SHORT_NAMES.get(model or "", model or "unknown model")


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:100] or UNKNOWN_TASK


@dataclass(frozen=True)
class TaskTypeSnapshot:
    slug: str
    name: str
    description: str
    model: str
    source: str
    keywords: tuple[str, ...]


@dataclass
class RoutingDecision:
    model: str
    payload: dict[str, Any]
    task_type: str | None
    method: str
    reason: str
    # True when the router picked the model, so it may also retry on a bigger one.
    routed: bool
    tag_mismatch: bool = False
    judge_call: JudgeCall | None = None
    conversation_key: str | None = None
    notes: list[str] = field(default_factory=list)


def conversation_key(project: str | None, payload: dict[str, Any]) -> str | None:
    """Same project + system prompt + opening message = same conversation."""
    messages = payload.get("messages") or []
    if not messages:
        return None
    material = json.dumps([project, payload.get("system"), messages[0]], sort_keys=True, default=str)
    return hashlib.sha256(material.encode()).hexdigest()


async def seed_builtin_task_types(db: Database) -> None:
    """Add any built-in task types missing from the database. Never overwrites a model
    the company has changed."""
    async with db.sessionmaker() as session:
        existing = set((await session.execute(select(TaskType.slug))).scalars())
        for t in BUILTIN_TASK_TYPES:
            if t.slug not in existing:
                session.add(TaskType(
                    slug=t.slug, name=t.name, description=t.description,
                    model=t.model, source="builtin", keywords=[],
                ))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()   # another process seeded at the same time


class Router:
    def __init__(self, db: Database, http: httpx.AsyncClient, settings: Settings) -> None:
        self.db = db
        self.http = http
        self.settings = settings
        self._task_types: dict[str, TaskTypeSnapshot] = {}
        self._loaded_at = 0.0

    # ----- task types -------------------------------------------------------

    def invalidate_cache(self) -> None:
        self._loaded_at = 0.0

    async def task_types(self) -> dict[str, TaskTypeSnapshot]:
        if time.monotonic() - self._loaded_at > TASK_TYPE_CACHE_SECONDS:
            async with self.db.sessionmaker() as session:
                rows = (await session.execute(select(TaskType))).scalars().all()
            self._task_types = {
                r.slug: TaskTypeSnapshot(r.slug, r.name, r.description, r.model, r.source, tuple(r.keywords or ()))
                for r in rows
            }
            self._loaded_at = time.monotonic()
        return self._task_types

    async def _create_discovered(
        self, name: str, model: str, keywords: list[str], project: str | None, reason: str
    ) -> TaskTypeSnapshot:
        slug = slugify(name)
        async with self.db.sessionmaker() as session:
            row = await session.get(TaskType, slug)
            if row is None:
                row = TaskType(
                    slug=slug, name=name[:1].upper() + name[1:], model=model, source="discovered",
                    description=f"Found automatically. {reason}".strip()[:1000], keywords=keywords,
                )
                session.add(row)
                session.add(RouterEvent(
                    kind="new_task_type",
                    project=project,
                    message=f"New task type found: {row.name} → {short_name(model)}",
                    details={"task_type": slug, "model": model, "keywords": keywords, "reason": reason},
                ))
                try:
                    await session.commit()
                except IntegrityError:
                    await session.rollback()
                    row = await session.get(TaskType, slug)
        self.invalidate_cache()
        return TaskTypeSnapshot(row.slug, row.name, row.description, row.model, row.source, tuple(row.keywords or ()))

    # ----- projects and conversations --------------------------------------

    async def _project_lock(self, project: str | None) -> str | None:
        if not project:
            return None
        async with self.db.sessionmaker() as session:
            row = await session.get(ProjectSettings, project)
        return row.locked_model if row and row.lock_enabled and row.locked_model else None

    async def _conversation_route(self, key: str) -> ConversationRoute | None:
        async with self.db.sessionmaker() as session:
            return await session.get(ConversationRoute, key)

    async def remember_conversation(self, key: str | None, project: str | None, model: str, task_type: str | None) -> None:
        if key is None:
            return
        async with self.db.sessionmaker() as session:
            row = await session.get(ConversationRoute, key)
            if row is None:
                session.add(ConversationRoute(key=key, project=project, model=model, task_type=task_type))
            else:
                row.model, row.task_type, row.last_used_at = model, task_type, utcnow()
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()

    # ----- the decision -----------------------------------------------------

    async def decide(
        self, payload: dict[str, Any], *, project: str | None, tag: str | None,
        budget_model: str | None = None, budget_reason: str = "",
    ) -> RoutingDecision:
        requested = payload.get("model") if isinstance(payload.get("model"), str) else None

        if budget_model:
            return self._apply_budget(payload, requested, budget_model, budget_reason)

        if not self.settings.routing_enabled:
            return RoutingDecision(requested or "", payload, None, "off", "Routing is switched off", routed=False)

        locked = await self._project_lock(project)
        if locked:
            return self._apply_lock(payload, requested, locked, project)

        types = await self.task_types()
        discovered = [KnownTaskType(t.slug, t.keywords) for t in types.values() if t.source == "discovered"]
        detection = detect(payload, discovered)
        tag_type = task_type_from_tag(tag, discovered)

        key = conversation_key(project, payload)
        is_follow_up = len(payload.get("messages") or []) > 1
        if is_follow_up and key:
            route = await self._conversation_route(key)
            if route is not None:
                return self._continue_conversation(payload, requested, route, detection, types, key)

        task_type, method, reason, mismatch, judge_call = await self._classify(
            payload, detection, tag, tag_type, types, project
        )
        types = await self.task_types()   # may include a type created just now
        target = types[task_type].model if task_type in types else DEFAULT_MODEL
        name = types[task_type].name if task_type in types else "Unclear task"
        decision = self._finish(
            payload, requested, target, task_type, method,
            f"{name} ({reason}) → {short_name(target)}", mismatch, judge_call, key,
        )
        await self.remember_conversation(key, project, decision.model, task_type)
        return decision

    def _apply_lock(self, payload: dict[str, Any], requested: str | None, locked: str, project: str | None) -> RoutingDecision:
        reason = f"Project lock: every request from this project uses {short_name(locked)}"
        try:
            adapted = compat.adapt(payload, locked)
            out, notes = adapted.payload, adapted.notes
        except compat.Incompatible:
            # The company chose this model explicitly, so send it there regardless.
            out, notes = {**payload, "model": locked}, []
        return RoutingDecision(locked, out, None, "lock", reason, routed=False, notes=notes)

    def _apply_budget(self, payload: dict[str, Any], requested: str | None, model: str, reason: str) -> RoutingDecision:
        """Over budget: send to the cheap model. routed=False, so no retry on a bigger model."""
        if requested == model:
            return RoutingDecision(model, payload, None, "budget", f"{reason} (already on {short_name(model)})", routed=False)
        try:
            adapted = compat.adapt(payload, model)
        except compat.Incompatible as exc:
            return RoutingDecision(
                requested or model, payload, None, "budget",
                f"{reason}, but kept {short_name(requested)} because {exc}", routed=False,
            )
        return RoutingDecision(
            model, adapted.payload, None, "budget", f"{reason} → {short_name(model)}", routed=False, notes=adapted.notes,
        )

    def _continue_conversation(
        self, payload: dict[str, Any], requested: str | None, route: ConversationRoute,
        detection, types: dict[str, TaskTypeSnapshot], key: str,
    ) -> RoutingDecision:
        current_tier = tier_of(route.model)
        if detection.confident and detection.task_type in types:
            candidate = types[detection.task_type].model
            if current_tier is not None and (tier_of(candidate) or 0) > current_tier:
                return self._finish(
                    payload, requested, candidate, detection.task_type, "conversation-upgrade",
                    f"{types[detection.task_type].name} in an ongoing conversation → moved up to {short_name(candidate)}",
                    False, None, key,
                )
        return self._finish(
            payload, requested, route.model, route.task_type, "conversation",
            f"Ongoing conversation → stays on {short_name(route.model)}", False, None, key,
        )

    async def _classify(self, payload, detection, tag, tag_type, types, project):
        """Returns (task_type, method, reason, tag_mismatch, judge_call)."""
        if tag_type and detection.task_type == tag_type:
            return tag_type, "rules+tag", "request and feature tag agree", False, None
        if tag_type and not detection.has_signal:
            return tag_type, "tag", "from the feature tag", False, None
        if not tag_type and detection.confident:
            return detection.task_type, "rules", "detected from the request", False, None

        mismatch = bool(tag_type and detection.has_signal and detection.task_type != tag_type)
        judge_call = await ask_judge(
            self.http,
            base_url=self.settings.anthropic_base_url,
            api_key=self.settings.anthropic_api_key,
            model=self.settings.judge_model,
            timeout_seconds=self.settings.judge_timeout_seconds,
            payload=payload,
            known=[TaskTypeInfo(t.slug, t.name, t.description) for t in types.values()],
            tag=tag,
        )
        verdict = judge_call.verdict
        why = "tag and request disagreed, Haiku decided" if mismatch else "checked by Haiku"

        if verdict and verdict.task_type:
            return verdict.task_type, "haiku", why, mismatch, judge_call
        if verdict and verdict.new_task_name:
            slug = slugify(verdict.new_task_name)
            if slug in types:   # Haiku described a type that already exists
                return slug, "haiku", why, mismatch, judge_call
            created = await self._create_discovered(
                verdict.new_task_name,
                DIFFICULTY_TO_MODEL[verdict.difficulty],
                verdict.keywords,
                project,
                verdict.reason,
            )
            return created.slug, "haiku-new", f"new task type, rated {verdict.difficulty}", mismatch, judge_call

        # Haiku couldn't help (unreachable, error or unusable answer): best guess.
        if tag_type:
            return tag_type, "fallback", "Haiku check failed, used the feature tag", mismatch, judge_call
        if detection.has_signal:
            return detection.task_type, "fallback", "Haiku check failed, used the best guess", mismatch, judge_call
        return UNKNOWN_TASK, "fallback", "couldn't tell, used the safe default", mismatch, judge_call

    def _finish(
        self, payload, requested, target, task_type, method, reason, mismatch, judge_call, key,
    ) -> RoutingDecision:
        if target == requested:
            return RoutingDecision(target, payload, task_type, method, reason, True, mismatch, judge_call, key)
        try:
            adapted = compat.adapt(payload, target)
        except compat.Incompatible as exc:
            return RoutingDecision(
                requested or target, payload, task_type, method,
                f"{reason}, but kept {short_name(requested)} because {exc}",
                False, mismatch, judge_call, key,
            )
        return RoutingDecision(
            target, adapted.payload, task_type, method, reason, True, mismatch, judge_call, key, adapted.notes,
        )
