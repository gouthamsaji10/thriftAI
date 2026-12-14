"""Changing routing settings: task-type models and per-project locks.
Shared by the admin API and the command line."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from thrift_ai.models import ProjectSettings, RequestLog, RouterEvent, TaskType
from thrift_ai.pricing import calculate_cost, find_price
from thrift_ai.routing.router import short_name
from thrift_ai.usage import Usage

LOCK_WARNING = (
    "Locking a project to one model is not recommended. Every request from this project "
    "will use {model}, whatever the task, so simple tasks stop going to cheaper models "
    "and hard tasks can't move up to a stronger one. This usually raises API costs."
)


class SettingsError(ValueError):
    pass


def validate_model(model: str) -> None:
    if find_price(model) is None:
        raise SettingsError(f"Unknown model '{model}'. Use a Claude model id such as claude-sonnet-5-5.")


async def set_task_type(session: AsyncSession, slug: str, *, model: str | None = None, name: str | None = None) -> TaskType:
    row = await session.get(TaskType, slug)
    if row is None:
        raise SettingsError(f"No task type '{slug}'.")
    changes = []
    if model is not None and model != row.model:
        validate_model(model)
        changes.append(f"model {short_name(row.model)} → {short_name(model)}")
        row.model = model
    if name is not None and name.strip() and name.strip() != row.name:
        changes.append(f"renamed '{row.name}' → '{name.strip()}'")
        row.name = name.strip()
    if changes:
        session.add(RouterEvent(
            kind="task_type_changed", project=None,
            message=f"{row.name}: {', '.join(changes)}",
            details={"task_type": slug, "model": row.model, "name": row.name},
        ))
    await session.commit()
    return row


@dataclass
class LockResult:
    project: str
    lock_enabled: bool
    locked_model: str | None
    warning: str | None
    # Last 30 days of this project's traffic, re-priced on the locked model.
    estimated_30d_cost_now_usd: Decimal | None = None
    estimated_30d_cost_locked_usd: Decimal | None = None


async def estimate_lock_impact(session: AsyncSession, project: str, model: str) -> tuple[Decimal, Decimal]:
    since = datetime.now(timezone.utc) - timedelta(days=30)
    rows = (await session.execute(
        select(RequestLog).where(
            RequestLog.project == project, RequestLog.created_at >= since, RequestLog.status_code == 200
        )
    )).scalars().all()
    now = Decimal(0)
    locked = Decimal(0)
    for r in rows:
        now += r.cost_usd or Decimal(0)
        if r.kind != "app":
            continue   # a locked project needs no router checks
        usage = Usage(
            input_tokens=r.input_tokens, output_tokens=r.output_tokens,
            cache_write_5m_tokens=r.cache_write_5m_tokens, cache_write_1h_tokens=r.cache_write_1h_tokens,
            cache_read_tokens=r.cache_read_tokens, web_search_requests=r.web_search_requests,
            speed=r.speed, inference_geo=r.inference_geo,
        )
        locked += calculate_cost(model, usage) or Decimal(0)
    return now, locked


async def get_lock(session: AsyncSession, project: str) -> LockResult:
    row = await session.get(ProjectSettings, project)
    enabled = bool(row and row.lock_enabled)
    model = row.locked_model if row else None
    return LockResult(project, enabled, model, LOCK_WARNING.format(model=short_name(model)) if enabled else None)


async def set_lock(session: AsyncSession, project: str, *, enabled: bool, model: str | None) -> LockResult:
    row = await session.get(ProjectSettings, project)
    if enabled:
        model = model or (row.locked_model if row else None)
        if not model:
            raise SettingsError("Choose a model to lock the project to.")
        validate_model(model)
    if row is None:
        row = ProjectSettings(project=project)
        session.add(row)
    was = (bool(row.lock_enabled), row.locked_model)
    row.lock_enabled = enabled
    if model:
        row.locked_model = model

    if (enabled, row.locked_model if enabled else None) != (was[0], was[1] if was[0] else None):
        message = (
            f"Project '{project}' locked to {short_name(model)} (automatic routing off)"
            if enabled else f"Project '{project}' unlocked (automatic routing back on)"
        )
        session.add(RouterEvent(kind="lock_changed", project=project, message=message,
                                details={"enabled": enabled, "model": row.locked_model}))
    await session.commit()

    result = await get_lock(session, project)
    if enabled:
        now, locked = await estimate_lock_impact(session, project, model)
        result.estimated_30d_cost_now_usd = now
        result.estimated_30d_cost_locked_usd = locked
    return result
