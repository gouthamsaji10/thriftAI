"""Read-only reporting endpoints. The CTO dashboard (step 3) is built on these."""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from datetime import time as dt_time
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, literal, select

from thrift_ai.models import RequestLog, RouterEvent
from thrift_ai.proxy.auth import is_admin

router = APIRouter(prefix="/api")

GROUP_COLUMNS = {
    "project": RequestLog.project,
    "team": RequestLog.team,
    "user": RequestLog.user_id,
    "feature": RequestLog.feature,
    "model": RequestLog.model,
    "api_key": RequestLog.api_key_id,
    "task_type": RequestLog.task_type,
}
GroupBy = Literal["project", "team", "user", "feature", "model", "api_key", "task_type"]


def _require_admin(request: Request) -> None:
    if not is_admin(request):
        raise HTTPException(status_code=401, detail="Admin token required.")


def _money(value: Decimal | None) -> str:
    # Sent as a string so no precision is lost on the way to the browser.
    return f"{Decimal(value or 0):.6f}"


@router.get("/usage/summary")
async def usage_summary(
    request: Request,
    group_by: GroupBy = "project",
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict:
    """Totals per project, team, user, feature, model, API key or task type, most expensive first.

    cost_usd is what was actually spent, including the router's own Haiku checks.
    baseline_cost_usd is what the same work would have cost on the models the apps asked
    for, without Thrift AI. savings_usd is the difference (negative means routing spent more,
    for example by moving hard tasks up to Opus).
    """
    _require_admin(request)
    column = GROUP_COLUMNS[group_by]
    is_app = RequestLog.kind == "app"
    cost = func.sum(RequestLog.cost_usd)
    baseline = func.sum(case((is_app, func.coalesce(RequestLog.baseline_cost_usd, RequestLog.cost_usd)), else_=0))
    overhead = func.sum(case((RequestLog.kind == "router", RequestLog.cost_usd), else_=0))
    query = select(
        column.label("group"),
        func.count().label("requests"),
        func.coalesce(func.sum(RequestLog.input_tokens), 0).label("input_tokens"),
        func.coalesce(func.sum(RequestLog.output_tokens), 0).label("output_tokens"),
        func.coalesce(func.sum(RequestLog.cache_read_tokens), 0).label("cache_read_tokens"),
        func.coalesce(
            func.sum(RequestLog.cache_write_5m_tokens + RequestLog.cache_write_1h_tokens), 0
        ).label("cache_write_tokens"),
        cost.label("cost_usd"),
        baseline.label("baseline_cost_usd"),
        overhead.label("router_overhead_usd"),
        func.sum(case((is_app, 1), else_=0)).label("app_requests"),
        func.sum(
            case((RequestLog.cost_usd.is_(None) & (RequestLog.status_code == 200), 1), else_=0)
        ).label("unpriced_requests"),
    ).group_by(column).order_by(func.coalesce(cost, 0).desc())
    if since is not None:
        query = query.where(RequestLog.created_at >= since)
    if until is not None:
        query = query.where(RequestLog.created_at < until)

    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).all()

    groups = [
        {
            "group": row.group,
            "requests": row.app_requests,
            "router_checks": row.requests - row.app_requests,
            "input_tokens": row.input_tokens,
            "output_tokens": row.output_tokens,
            "cache_read_tokens": row.cache_read_tokens,
            "cache_write_tokens": row.cache_write_tokens,
            "cost_usd": _money(row.cost_usd),
            "baseline_cost_usd": _money(row.baseline_cost_usd),
            "savings_usd": _money(Decimal(row.baseline_cost_usd or 0) - Decimal(row.cost_usd or 0)),
            "router_overhead_usd": _money(row.router_overhead_usd),
            "unpriced_requests": row.unpriced_requests,
        }
        for row in rows
    ]
    total = sum((Decimal(g["cost_usd"]) for g in groups), Decimal(0))
    total_baseline = sum((Decimal(g["baseline_cost_usd"]) for g in groups), Decimal(0))
    return {
        "group_by": group_by,
        "total_cost_usd": _money(total),
        "total_baseline_cost_usd": _money(total_baseline),
        "total_savings_usd": _money(total_baseline - total),
        "groups": groups,
    }


def request_json(r: RequestLog) -> dict:
    return {
        "id": r.id,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "project": r.project,
        "team": r.team,
        "user": r.user_id,
        "feature": r.feature,
        "requested_model": r.requested_model,
        "model": r.model,
        "stream": r.is_stream,
        "status_code": r.status_code,
        "stop_reason": r.stop_reason,
        "error_type": r.error_type,
        "latency_ms": r.latency_ms,
        "input_tokens": r.input_tokens,
        "output_tokens": r.output_tokens,
        "cache_read_tokens": r.cache_read_tokens,
        "cache_write_tokens": r.cache_write_5m_tokens + r.cache_write_1h_tokens,
        "cost_usd": None if r.cost_usd is None else _money(r.cost_usd),
        "baseline_cost_usd": None if r.baseline_cost_usd is None else _money(r.baseline_cost_usd),
        "kind": r.kind,
        "parent_request_id": r.parent_request_id,
        "task_type": r.task_type,
        "routing_method": r.routing_method,
        "routing_reason": r.routing_reason,
        "tag_mismatch": r.tag_mismatch,
        "escalated_from_model": r.escalated_from_model,
    }


@router.get("/requests")
async def recent_requests(request: Request, limit: int = Query(50, ge=1, le=500)) -> dict:
    """The most recent requests, newest first."""
    _require_admin(request)
    query = select(RequestLog).order_by(RequestLog.created_at.desc()).limit(limit)
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).scalars().all()
    return {"requests": [request_json(r) for r in rows]}


# ----- spend over time -------------------------------------------------------

SPLIT_COLUMNS = {
    "model": RequestLog.model,
    "task_type": RequestLog.task_type,
    "project": RequestLog.project,
    "team": RequestLog.team,
}


def _hour_bucket(dialect: str):
    """Start of the UTC hour, in SQL. Hours are re-grouped into local days in Python."""
    if dialect == "postgresql":
        return func.date_trunc("hour", RequestLog.created_at)
    return func.strftime("%Y-%m-%d %H:00:00", RequestLog.created_at)


def _as_utc(value) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@router.get("/usage/timeseries")
async def usage_timeseries(
    request: Request,
    bucket: Literal["hour", "day"] = "day",
    since: datetime | None = None,
    until: datetime | None = None,
    tz: str = "UTC",
    split_by: Literal["model", "task_type", "project", "team"] | None = None,
) -> dict:
    """Spend per hour or per day, in the viewer's time zone (e.g. tz=Australia/Melbourne).

    Defaults to the last 30 days. Each point has actual cost, baseline cost (what the
    apps' own model choices would have cost) and request count; with split_by, cost is
    also broken down per model, task type, project or team.
    """
    _require_admin(request)
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(status_code=400, detail=f"Unknown time zone '{tz}'.")
    until = _as_utc(until) if until else datetime.now(timezone.utc)
    since = _as_utc(since) if since else until - timedelta(days=30)

    hour = _hour_bucket(request.app.state.db.engine.dialect.name).label("hour")
    is_app = RequestLog.kind == "app"
    split_col = SPLIT_COLUMNS[split_by].label("split") if split_by else literal(None).label("split")
    query = (
        select(
            hour,
            split_col,
            func.sum(RequestLog.cost_usd).label("cost"),
            func.sum(case((is_app, func.coalesce(RequestLog.baseline_cost_usd, RequestLog.cost_usd)), else_=0)).label("baseline"),
            func.sum(case((is_app, 1), else_=0)).label("requests"),
        )
        .where(RequestLog.created_at >= since, RequestLog.created_at < until)
        .group_by(hour, split_col)
    )
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).all()

    points: dict[datetime, dict] = {}

    def bucket_start(utc_hour: datetime) -> datetime:
        local = utc_hour.astimezone(zone)
        return local.replace(minute=0, second=0, microsecond=0) if bucket == "hour" else local.replace(
            hour=0, minute=0, second=0, microsecond=0
        )

    for row in rows:
        start = bucket_start(_as_utc(row.hour))
        point = points.setdefault(start, {"cost": Decimal(0), "baseline": Decimal(0), "requests": 0, "split": {}})
        point["cost"] += Decimal(row.cost or 0)
        point["baseline"] += Decimal(row.baseline or 0)
        point["requests"] += row.requests or 0
        if split_by:
            key = row.split or "(none)"
            point["split"][key] = point["split"].get(key, Decimal(0)) + Decimal(row.cost or 0)

    # Fill empty buckets so charts show gaps as zero rather than skipping them.
    cursor = bucket_start(since.replace(minute=0, second=0, microsecond=0))
    last = bucket_start(until)
    filled = []
    while cursor <= last:
        p = points.get(cursor, {"cost": Decimal(0), "baseline": Decimal(0), "requests": 0, "split": {}})
        entry = {
            "start": cursor.isoformat(),
            "cost_usd": _money(p["cost"]),
            "baseline_cost_usd": _money(p["baseline"]),
            "savings_usd": _money(p["baseline"] - p["cost"]),
            "requests": p["requests"],
        }
        if split_by:
            entry["split"] = {k: _money(v) for k, v in sorted(p["split"].items())}
        filled.append(entry)
        if bucket == "day":
            # Next local midnight (days are 23 or 25 hours long when daylight saving changes).
            cursor = datetime.combine(cursor.date() + timedelta(days=1), dt_time.min, tzinfo=zone)
        else:
            cursor = (cursor.astimezone(timezone.utc) + timedelta(hours=1)).astimezone(zone)
    return {"bucket": bucket, "tz": tz, "split_by": split_by, "points": filled}


# ----- live feed -------------------------------------------------------------

LIVE_POLL_SECONDS = 1.0
LIVE_HEARTBEAT_SECONDS = 15.0


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/live")
async def live_feed(request: Request, duration: float = Query(0, ge=0, le=3600)) -> StreamingResponse:
    """Server-sent events: `request` for every request as it's logged, `event` for new task
    types, lock changes and retries. Starts from now. `duration` (seconds) ends the stream
    early, mainly for tests; 0 means keep going until the viewer disconnects."""
    _require_admin(request)
    db = request.app.state.db

    async def stream():
        async with db.sessionmaker() as session:
            last_event_id = (await session.execute(select(func.max(RouterEvent.id)))).scalar() or 0
        cursor = datetime.now(timezone.utc)
        seen_at_cursor: set[str] = set()
        started = time.monotonic()
        last_sent = started
        yield "retry: 3000\n\n"
        while True:
            if await request.is_disconnected():
                return
            async with db.sessionmaker() as session:
                logs = (await session.execute(
                    select(RequestLog).where(RequestLog.created_at >= cursor)
                    .order_by(RequestLog.created_at).limit(500)
                )).scalars().all()
                events = (await session.execute(
                    select(RouterEvent).where(RouterEvent.id > last_event_id).order_by(RouterEvent.id)
                )).scalars().all()
            for r in logs:
                if r.id in seen_at_cursor:
                    continue
                created = _as_utc(r.created_at)
                if created > cursor:
                    cursor, seen_at_cursor = created, set()
                seen_at_cursor.add(r.id)
                yield _sse("request", request_json(r))
                last_sent = time.monotonic()
            for e in events:
                last_event_id = e.id
                yield _sse("event", {
                    "id": e.id, "created_at": e.created_at.isoformat() if e.created_at else None,
                    "kind": e.kind, "project": e.project, "message": e.message, "details": e.details or {},
                })
                last_sent = time.monotonic()
            now = time.monotonic()
            if duration and now - started >= duration:
                return
            if now - last_sent >= LIVE_HEARTBEAT_SECONDS:
                yield ": keep-alive\n\n"
                last_sent = now
            await asyncio.sleep(LIVE_POLL_SECONDS)

    return StreamingResponse(
        stream(), media_type="text/event-stream",
        headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
    )
