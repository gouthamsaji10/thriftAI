"""Read-only reporting endpoints. The CTO dashboard (step 3) is built on these."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import case, func, select

from thrift_ai.models import RequestLog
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


@router.get("/requests")
async def recent_requests(request: Request, limit: int = Query(50, ge=1, le=500)) -> dict:
    """The most recent requests, newest first."""
    _require_admin(request)
    query = select(RequestLog).order_by(RequestLog.created_at.desc()).limit(limit)
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).scalars().all()
    return {
        "requests": [
            {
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
            for r in rows
        ]
    }
