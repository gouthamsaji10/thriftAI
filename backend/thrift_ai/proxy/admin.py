"""Admin endpoints for routing settings and the event feed. The dashboard (step 3) uses
these for its task-type table, the project lock toggle and the live feed."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from thrift_ai.keys import create_key, revoke_key
from thrift_ai.models import ApiKey, RouterEvent, TaskType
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


@router.get("/projects/{project}/lock/estimate")
async def lock_estimate(project: str, request: Request, model: str = Query(...)) -> dict:
    """What the last 30 days of this project would have cost on one model, before locking it."""
    _require_admin(request)
    try:
        admin_ops.validate_model(model)
    except admin_ops.SettingsError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    async with request.app.state.db.sessionmaker() as session:
        now, locked = await admin_ops.estimate_lock_impact(session, project, model)
    return {
        "project": project,
        "model": model,
        "warning": admin_ops.LOCK_WARNING.format(model=admin_ops.short_name(model)),
        "estimated_30d_cost_now_usd": _money(now),
        "estimated_30d_cost_locked_usd": _money(locked),
    }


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


# ----- API keys --------------------------------------------------------------


def _key_json(k: ApiKey) -> dict:
    return {
        "id": k.id, "name": k.name, "prefix": k.key_prefix, "project": k.project, "team": k.team,
        "created_at": k.created_at.isoformat() if k.created_at else None,
        "revoked_at": k.revoked_at.isoformat() if k.revoked_at else None,
        "active": k.revoked_at is None,
    }


@router.get("/keys")
async def list_keys(request: Request) -> dict:
    _require_admin(request)
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(select(ApiKey).order_by(ApiKey.id.desc()))).scalars().all()
    return {"keys": [_key_json(k) for k in rows]}


class NewKey(BaseModel):
    name: str
    project: str
    team: str


@router.post("/keys", status_code=201)
async def new_key(body: NewKey, request: Request) -> dict:
    """Creates a key. The full key is in this response only; it can't be shown again."""
    _require_admin(request)
    fields = {k: v.strip() for k, v in body.model_dump().items()}
    missing = [k for k, v in fields.items() if not v]
    if missing:
        raise HTTPException(status_code=400, detail=f"Please fill in: {', '.join(missing)}.")
    if any(len(v) > 200 for v in fields.values()):
        raise HTTPException(status_code=400, detail="Names must be 200 characters or fewer.")
    async with request.app.state.db.sessionmaker() as session:
        row, raw_key = await create_key(session, **fields)
        session.add(RouterEvent(kind="key_created", project=row.project,
                                message=f"API key '{row.name}' created for {row.project} ({row.team})",
                                details={"key_id": row.id}))
        await session.commit()
        return {**_key_json(row), "key": raw_key}


@router.post("/keys/{key_id}/revoke")
async def revoke(key_id: int, request: Request) -> dict:
    _require_admin(request)
    async with request.app.state.db.sessionmaker() as session:
        if not await revoke_key(session, key_id):
            raise HTTPException(status_code=404, detail="No active key with that id.")
        row = await session.get(ApiKey, key_id)
        session.add(RouterEvent(kind="key_revoked", project=row.project,
                                message=f"API key '{row.name}' revoked", details={"key_id": key_id}))
        await session.commit()
        return _key_json(row)


# ----- currency --------------------------------------------------------------


@router.get("/fx")
async def fx_rate(request: Request) -> dict:
    _require_admin(request)
    rate = await request.app.state.fx.get()
    return {"usd_to_aud": f"{rate.usd_to_aud}", "as_of": rate.as_of, "source": rate.source}
