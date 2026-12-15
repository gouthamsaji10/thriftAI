"""Dashboard endpoints for budgets and alerts."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from thrift_ai.access import actor_from_request, require_budget_access
from thrift_ai.budgets.engine import BudgetEngine, BudgetSnapshot
from thrift_ai.budgets.notify import is_email, parse_emails
from thrift_ai.budgets.rules import (
    ACTION_INFO,
    ACTIONS,
    ALLOWED_THRESHOLDS,
    DEFAULT_THRESHOLDS,
    WARN,
    clean_thresholds,
)
from thrift_ai.models import ApiKey, Budget, BudgetAlert, RequestLog, RouterEvent

router = APIRouter(prefix="/api")

MAX_LIMIT_AUD = Decimal("100000000")


def _engine(request: Request) -> BudgetEngine:
    return request.app.state.budgets


async def _budget_json(request: Request, b: Budget) -> dict:
    snap = BudgetSnapshot.of(b)
    status = await _engine(request).status(snap)
    return {
        "id": b.id, "scope": b.scope, "target": b.target, "period": b.period,
        "limit_aud": f"{b.limit_aud:.2f}", "thresholds": list(b.thresholds or []), "action": b.action,
        "emails": list(b.emails or []), "slack_channels": list(b.slack_channels or []),
        "teams_channels": list(b.teams_channels or []), "enabled": b.enabled,
        "created_by": b.created_by, "updated_by": b.updated_by,
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "updated_at": b.updated_at.isoformat() if b.updated_at else None,
        "status": {
            "period_start": status.period_start.isoformat(),
            "resets_on": status.resets_on.isoformat(),
            "spend_usd": f"{status.spend_usd:.6f}",
            "spend_aud": f"{status.spend_aud:.2f}",
            "percent": round(status.percent, 1),
            "over": status.over,
            # The action only bites once the limit is reached.
            "action_active": status.over and b.action != WARN and b.enabled,
        },
    }


@router.get("/budgets/options")
async def budget_options(request: Request) -> dict:
    """Everything the budget form needs: choices, warnings, known teams/projects, channels."""
    actor_from_request(request)
    settings = request.app.state.settings
    notifier = request.app.state.notifier
    async with request.app.state.db.sessionmaker() as session:
        teams = set((await session.execute(select(ApiKey.team).distinct())).scalars())
        teams |= set((await session.execute(select(RequestLog.team).distinct())).scalars())
        projects = set((await session.execute(select(ApiKey.project).distinct())).scalars())
        projects |= set((await session.execute(select(RequestLog.project).distinct())).scalars())
    return {
        "scopes": ["team", "project"],
        "periods": ["monthly"],
        "thresholds": list(ALLOWED_THRESHOLDS),
        "default_thresholds": list(DEFAULT_THRESHOLDS),
        "actions": [
            {"value": a.value, "label": a.label, "summary": a.summary, "recommended": a.recommended, "warning": a.warning}
            for a in ACTION_INFO.values()
        ],
        "default_action": WARN,
        "teams": sorted(t for t in teams if t),
        "projects": sorted(p for p in projects if p),
        "timezone": settings.budget_timezone,
        "default_emails": parse_emails(settings.alert_default_emails),
        "channels": {
            "email": {
                "resend": bool(settings.resend_api_key),
                "from": settings.alert_email_from,
                "test_inbox": bool(settings.smtp_host),
            },
            "slack": sorted(notifier.slack),
            "teams": sorted(notifier.teams),
        },
    }


@router.get("/budgets")
async def list_budgets(request: Request) -> dict:
    actor_from_request(request)
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(select(Budget).order_by(Budget.scope, Budget.target))).scalars().all()
    return {"budgets": [await _budget_json(request, b) for b in rows]}


class BudgetIn(BaseModel):
    scope: Literal["team", "project"] | None = None
    target: str | None = None
    period: Literal["monthly"] | None = None
    limit_aud: str | float | None = None
    thresholds: list[int] | None = None
    action: str | None = None
    emails: list[str] | None = None
    slack_channels: list[str] | None = None
    teams_channels: list[str] | None = None
    enabled: bool | None = None


def _apply(row: Budget, body: BudgetIn, request: Request) -> None:
    """Validates and copies the fields that were sent onto the row."""
    notifier = request.app.state.notifier
    if body.target is not None:
        target = body.target.strip()
        if not target or len(target) > 200:
            raise HTTPException(400, "Pick a team or project name (up to 200 characters).")
        row.target = target
    if body.scope is not None:
        row.scope = body.scope
    if body.period is not None:
        row.period = body.period
    if body.limit_aud is not None:
        try:
            limit = Decimal(str(body.limit_aud)).quantize(Decimal("0.01"))
        except InvalidOperation:
            raise HTTPException(400, "The limit must be a number, in Australian dollars.")
        if not (Decimal("0") < limit <= MAX_LIMIT_AUD):
            raise HTTPException(400, "The limit must be more than A$0.")
        row.limit_aud = limit
    if body.thresholds is not None:
        try:
            row.thresholds = clean_thresholds(body.thresholds)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if body.action is not None:
        if body.action not in ACTIONS:
            raise HTTPException(400, f"Action must be one of: {', '.join(ACTIONS)}.")
        row.action = body.action
    if body.emails is not None:
        emails = sorted({e.strip().lower() for e in body.emails if e.strip()})
        bad = [e for e in emails if not is_email(e)]
        if bad:
            raise HTTPException(400, f"Not a valid email address: {bad[0]}")
        row.emails = emails
    for field, known, label in (
        ("slack_channels", notifier.slack, "Slack"), ("teams_channels", notifier.teams, "Teams"),
    ):
        names = getattr(body, field)
        if names is not None:
            unknown = [n for n in names if n not in known]
            if unknown:
                raise HTTPException(400, f"No {label} channel called '{unknown[0]}' is set up in .env.")
            setattr(row, field, sorted(set(names)))
    if body.enabled is not None:
        row.enabled = body.enabled


def _describe(b: Budget) -> str:
    return f"{b.scope.capitalize()} {b.target}: A${b.limit_aud:,.2f} a month, alerts at " + \
        ", ".join(f"{t}%" for t in b.thresholds) + f", {ACTION_INFO[b.action].label.lower()} when used up"


@router.post("/budgets", status_code=201)
async def create_budget(body: BudgetIn, request: Request) -> dict:
    actor = actor_from_request(request)
    if not body.scope or not body.target or body.limit_aud is None:
        raise HTTPException(400, "Please choose a team or project and a monthly limit.")
    require_budget_access(actor, body.scope, body.target.strip())
    row = Budget(
        period="monthly", thresholds=list(DEFAULT_THRESHOLDS), action=WARN,
        emails=[], slack_channels=[], teams_channels=[], enabled=True,
        created_by=actor.label, updated_by=actor.label,
    )
    if body.emails is None:
        body.emails = parse_emails(request.app.state.settings.alert_default_emails)
    _apply(row, body, request)
    async with request.app.state.db.sessionmaker() as session:
        session.add(row)
        try:
            await session.flush()
        except IntegrityError:
            raise HTTPException(409, f"The {row.scope} '{row.target}' already has a monthly budget. Edit that one instead.")
        session.add(RouterEvent(kind="budget_changed", project=row.target if row.scope == "project" else None,
                                message=f"Budget added by {actor.label}. {_describe(row)}",
                                details={"budget_id": row.id, "by": actor.label}))
        await session.commit()
    _engine(request).invalidate()
    return await _budget_json(request, row)


async def _get(session, budget_id: int) -> Budget:
    row = await session.get(Budget, budget_id)
    if row is None:
        raise HTTPException(404, "No budget with that id.")
    return row


@router.patch("/budgets/{budget_id}")
async def update_budget(budget_id: int, body: BudgetIn, request: Request) -> dict:
    actor = actor_from_request(request)
    async with request.app.state.db.sessionmaker() as session:
        row = await _get(session, budget_id)
        require_budget_access(actor, row.scope, row.target)
        _apply(row, body, request)
        require_budget_access(actor, row.scope, row.target)
        row.updated_by = actor.label
        row.updated_at = datetime.now(timezone.utc)
        session.add(RouterEvent(kind="budget_changed", project=row.target if row.scope == "project" else None,
                                message=f"Budget changed by {actor.label}. {_describe(row)}",
                                details={"budget_id": row.id, "by": actor.label}))
        try:
            await session.commit()
        except IntegrityError:
            raise HTTPException(409, f"The {row.scope} '{row.target}' already has a monthly budget.")
    _engine(request).invalidate()
    return await _budget_json(request, row)


@router.delete("/budgets/{budget_id}")
async def delete_budget(budget_id: int, request: Request) -> dict:
    actor = actor_from_request(request)
    async with request.app.state.db.sessionmaker() as session:
        row = await _get(session, budget_id)
        require_budget_access(actor, row.scope, row.target)
        # Delete its alert history explicitly too (SQLite doesn't enforce ON DELETE CASCADE by default).
        for alert in (await session.execute(select(BudgetAlert).where(BudgetAlert.budget_id == budget_id))).scalars():
            await session.delete(alert)
        await session.delete(row)
        session.add(RouterEvent(kind="budget_changed", project=row.target if row.scope == "project" else None,
                                message=f"Budget for {row.scope} {row.target} removed by {actor.label}",
                                details={"budget_id": budget_id, "by": actor.label}))
        await session.commit()
    _engine(request).invalidate()
    return {"deleted": budget_id}


@router.post("/budgets/{budget_id}/test")
async def test_alert(budget_id: int, request: Request) -> dict:
    """Sends a test alert to the budget's recipients and says what happened per channel."""
    actor = actor_from_request(request)
    async with request.app.state.db.sessionmaker() as session:
        row = await _get(session, budget_id)
    require_budget_access(actor, row.scope, row.target)
    snap = BudgetSnapshot.of(row)
    if not (snap.emails or snap.slack_channels or snap.teams_channels):
        raise HTTPException(400, "This budget has nobody to alert yet. Add an email address or a channel first.")
    engine = _engine(request)
    status = await engine.status(snap, fresh=True)
    deliveries = await engine.send(snap, engine.message_for(snap, status, 0, test=True))
    return {"deliveries": deliveries}


@router.get("/budget-alerts")
async def list_alerts(request: Request, limit: int = Query(50, ge=1, le=500)) -> dict:
    """Alerts sent, newest first."""
    actor_from_request(request)
    query = (select(BudgetAlert, Budget).join(Budget, Budget.id == BudgetAlert.budget_id)
             .order_by(BudgetAlert.id.desc()).limit(limit * 3))
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).all()
    alerts = [
        {"id": a.id, "budget_id": b.id, "scope": b.scope, "target": b.target, "threshold": a.threshold,
         "period_start": a.period_start.isoformat(), "spend_aud": f"{a.spend_aud:.2f}", "limit_aud": f"{a.limit_aud:.2f}",
         "deliveries": a.deliveries or {}, "created_at": a.created_at.isoformat() if a.created_at else None}
        for a, b in rows if "skipped" not in (a.deliveries or {})
    ]
    return {"alerts": alerts[:limit]}
