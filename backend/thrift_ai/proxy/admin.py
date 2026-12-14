"""Admin endpoints for routing settings and the event feed. The dashboard (step 3) uses
these for its task-type table, the project lock toggle and the live feed."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from thrift_ai.models import RouterEvent, TaskType
from thrift_ai.proxy.auth import is_admin
from thrift_ai.routing import admin_ops

router = APIRouter(prefix="/api")


def _require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(status_code=401, detail="Admin token required.")


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.6f}"


def _task_type_json(t: TaskType) -> dict:
    return {
        "slug": t.slug, "name": t.name, "description": t.description, "model": t.model,
        "source": t.source, "keywords": t.keywords or [],
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


@router.get("/task-types")
async def list_task_types(request: Request) -> dict:
    _require_admin(request)
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(select(TaskType).order_by(TaskType.source, TaskType.slug))).scalars().all()
    return {"task_types": [_task_type_json(t) for t in rows]}


class TaskTypeUpdate(BaseModel):
    model: str | None = None
    name: str | None = None


@router.patch("/task-types/{slug}")
async def update_task_type(slug: str, body: TaskTypeUpdate, request: Request) -> dict:
    _require_admin(request)
    async with request.app.state.db.sessionmaker() as session:
        try:
            row = await admin_ops.set_task_type(session, slug, model=body.model, name=body.name)
        except admin_ops.SettingsError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        result = _task_type_json(row)
    request.app.state.router.invalidate_cache()
    return result


def _lock_json(result: admin_ops.LockResult) -> dict:
    return {
        "project": result.project,
        "lock_enabled": result.lock_enabled,
        "locked_model": result.locked_model,
        "warning": result.warning,
        "estimated_30d_cost_now_usd": _money(result.estimated_30d_cost_now_usd),
        "estimated_30d_cost_locked_usd": _money(result.estimated_30d_cost_locked_usd),
    }


@router.get("/projects/{project}/lock")
async def get_lock(project: str, request: Request) -> dict:
    _require_admin(request)
    async with request.app.state.db.sessionmaker() as session:
        return _lock_json(await admin_ops.get_lock(session, project))


class LockUpdate(BaseModel):
    enabled: bool
    model: str | None = None


@router.put("/projects/{project}/lock")
async def set_lock(project: str, body: LockUpdate, request: Request) -> dict:
    _require_admin(request)
    async with request.app.state.db.sessionmaker() as session:
        try:
            result = await admin_ops.set_lock(session, project, enabled=body.enabled, model=body.model)
        except admin_ops.SettingsError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return _lock_json(result)


@router.get("/events")
async def list_events(request: Request, limit: int = Query(50, ge=1, le=500), after_id: int = 0) -> dict:
    """Newest first. Pass after_id to fetch only events newer than one you already have."""
    _require_admin(request)
    query = select(RouterEvent).where(RouterEvent.id > after_id).order_by(RouterEvent.id.desc()).limit(limit)
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).scalars().all()
    return {
        "events": [
            {"id": e.id, "created_at": e.created_at.isoformat() if e.created_at else None,
             "kind": e.kind, "project": e.project, "message": e.message, "details": e.details or {}}
            for e in rows
        ]
    }
