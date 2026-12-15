"""Budget spend, enforcement on each request, and alerts.

- Spend for a budget = everything its team or project spent since midnight on the 1st
  (budget time zone), including Thrift's own Haiku checks, converted to AUD at today's rate.
- Each request asks `enforcement()` whether a used-up budget switches it to a cheaper model
  or blocks it. Spend is cached for a few seconds, so a handful of requests can slip past
  the limit right as it is reached.
- `check_all()` runs in the background every THRIFT_BUDGET_CHECK_SECONDS and sends each
  alert point at most once per budget per month.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from thrift_ai.budgets.notify import AlertMessage, Notifier
from thrift_ai.budgets.rules import (
    ACTION_INFO,
    BLOCK,
    DOWNGRADE,
    STRICTNESS,
    WARN,
    local_midnight_utc,
    month_start,
    next_month,
)
from thrift_ai.config import Settings
from thrift_ai.db import Database
from thrift_ai.fx import FxRates
from thrift_ai.models import Budget, BudgetAlert, RequestLog, RouterEvent

log = logging.getLogger("thrift_ai.budgets")

BUDGET_CACHE_SECONDS = 5.0
SPEND_CACHE_SECONDS = 5.0
CENT = Decimal("0.01")


@dataclass(frozen=True)
class BudgetSnapshot:
    id: int
    scope: str
    target: str
    limit_aud: Decimal
    thresholds: tuple[int, ...]
    action: str
    emails: tuple[str, ...]
    slack_channels: tuple[str, ...]
    teams_channels: tuple[str, ...]
    enabled: bool

    @classmethod
    def of(cls, b: Budget) -> "BudgetSnapshot":
        return cls(
            b.id, b.scope, b.target, Decimal(b.limit_aud), tuple(b.thresholds or ()), b.action,
            tuple(b.emails or ()), tuple(b.slack_channels or ()), tuple(b.teams_channels or ()), b.enabled,
        )

    @property
    def label(self) -> str:
        return f"{self.scope.capitalize()} {self.target}"


@dataclass(frozen=True)
class BudgetStatus:
    period_start: date
    resets_on: date
    spend_usd: Decimal
    spend_aud: Decimal
    usd_to_aud: Decimal
    percent: float
    over: bool


@dataclass(frozen=True)
class Enforcement:
    action: str          # "downgrade" or "block"
    budget: BudgetSnapshot
    status: BudgetStatus

    @property
    def message(self) -> str:
        if self.action == BLOCK:
            return (
                f"The monthly budget for {self.budget.scope} '{self.budget.target}' "
                f"(A${self.budget.limit_aud:,.2f}) has been used up, so Thrift AI is blocking requests "
                f"until {self.status.resets_on:%-d %B} or until the limit is raised."
            )
        return f"{self.budget.label} is over its monthly budget, so requests go to the cheapest model"


def _aud(value: Decimal) -> str:
    return f"A${value.quantize(CENT, ROUND_HALF_UP):,.2f}"


class BudgetEngine:
    def __init__(self, db: Database, fx: FxRates, notifier: Notifier, settings: Settings) -> None:
        self.db = db
        self.fx = fx
        self.notifier = notifier
        self.settings = settings
        self._budgets: list[BudgetSnapshot] = []
        self._budgets_loaded = 0.0
        self._spend: dict[tuple[str, str, date], tuple[float, Decimal]] = {}

    def invalidate(self) -> None:
        self._budgets_loaded = 0.0
        self._spend.clear()

    async def budgets(self) -> list[BudgetSnapshot]:
        if time.monotonic() - self._budgets_loaded > BUDGET_CACHE_SECONDS:
            async with self.db.sessionmaker() as session:
                rows = (await session.execute(select(Budget))).scalars().all()
            self._budgets = [BudgetSnapshot.of(b) for b in rows]
            self._budgets_loaded = time.monotonic()
        return self._budgets

    # ----- spend ---------------------------------------------------------------

    async def _spend_usd(self, scope: str, target: str, start: date, *, fresh: bool = False) -> Decimal:
        key = (scope, target, start)
        cached = self._spend.get(key)
        if cached and not fresh and time.monotonic() - cached[0] < SPEND_CACHE_SECONDS:
            return cached[1]
        column = RequestLog.team if scope == "team" else RequestLog.project
        since = local_midnight_utc(start, self.settings.budget_timezone)
        until = local_midnight_utc(next_month(start), self.settings.budget_timezone)
        query = select(func.coalesce(func.sum(RequestLog.cost_usd), 0)).where(
            column == target, RequestLog.created_at >= since, RequestLog.created_at < until,
        )
        async with self.db.sessionmaker() as session:
            value = Decimal(str((await session.execute(query)).scalar() or 0))
        self._spend[key] = (time.monotonic(), value)
        return value

    async def status(self, budget: BudgetSnapshot, *, now: datetime | None = None, fresh: bool = False) -> BudgetStatus:
        now = now or datetime.now(timezone.utc)
        start = month_start(now, self.settings.budget_timezone)
        spend_usd = await self._spend_usd(budget.scope, budget.target, start, fresh=fresh)
        rate = (await self.fx.get()).usd_to_aud
        spend_aud = spend_usd * rate
        percent = float(spend_aud / budget.limit_aud * 100) if budget.limit_aud > 0 else 0.0
        return BudgetStatus(
            period_start=start, resets_on=next_month(start), spend_usd=spend_usd, spend_aud=spend_aud,
            usd_to_aud=rate, percent=percent, over=spend_aud >= budget.limit_aud,
        )

    # ----- enforcement on each request -----------------------------------------

    async def enforcement(self, *, team: str | None, project: str | None) -> Enforcement | None:
        """The strictest action from a used-up budget that covers this team or project."""
        strictest: Enforcement | None = None
        for budget in await self.budgets():
            if not budget.enabled or budget.action == WARN:
                continue
            if not ((budget.scope == "team" and budget.target == team)
                    or (budget.scope == "project" and budget.target == project)):
                continue
            status = await self.status(budget)
            if not status.over:
                continue
            if strictest is None or STRICTNESS[budget.action] > STRICTNESS[strictest.action]:
                strictest = Enforcement(budget.action, budget, status)
        return strictest

    # ----- alerts ----------------------------------------------------------------

    def message_for(self, budget: BudgetSnapshot, status: BudgetStatus, threshold: int, *, test: bool = False) -> AlertMessage:
        reached = threshold >= 100
        if test:
            # Sent by "Send Alert": a status update that also proves delivery works.
            title = f"{budget.label} budget: {status.percent:.0f}% used this month"
            upcoming = [t for t in sorted(budget.thresholds) if t > status.percent]
            summary = f"Here's where {budget.label} stands today. " + (
                f"Your next alert comes at {upcoming[0]}%." if upcoming
                else "It has passed all of its alert points this month."
            )
            level = "info"
        elif reached:
            title = f"{budget.label} has used up its monthly budget"
            summary = {
                WARN: "Requests keep working as normal. Consider raising the limit or looking at what is driving the spend.",
                DOWNGRADE: "Thrift AI is now sending this budget's requests to Haiku, the cheapest model, until the month ends. Answers may be lower quality.",
                BLOCK: "Thrift AI is now blocking this budget's requests until the month ends or the limit is raised.",
            }[budget.action]
            level = "critical"
        else:
            title = f"{budget.label} has used {threshold}% of its monthly budget"
            summary = f"At 100%: {ACTION_INFO[budget.action].summary[0].lower()}{ACTION_INFO[budget.action].summary[1:]}"
            level = "warning"
        facts = [
            ("Spent this month", f"{_aud(status.spend_aud)} (US${status.spend_usd.quantize(CENT, ROUND_HALF_UP):,.2f})"),
            ("Monthly limit", _aud(budget.limit_aud)),
            ("Used", f"{status.percent:.0f}%"),
            ("When the limit is reached", ACTION_INFO[budget.action].label),
            ("Resets on", f"{status.resets_on:%-d %B %Y}"),
        ]
        link = f"{self.settings.dashboard_url.rstrip('/')}/budgets" if self.settings.dashboard_url else None
        return AlertMessage(title=title, summary=summary, facts=facts, level=level, link=link)

    async def send(self, budget: BudgetSnapshot, message: AlertMessage) -> dict[str, str]:
        return await self.notifier.send(
            message, emails=list(budget.emails), slack=list(budget.slack_channels), teams=list(budget.teams_channels),
        )

    async def check_all(self, *, now: datetime | None = None) -> list[BudgetAlert]:
        """Sends any alert points crossed since the last check. Returns the alerts sent."""
        sent: list[BudgetAlert] = []
        self.invalidate()
        for budget in await self.budgets():
            if not budget.enabled:
                continue
            status = await self.status(budget, now=now, fresh=True)
            points = set(budget.thresholds)
            if budget.action != WARN:
                points.add(100)   # the moment the action starts is always announced
            crossed = [t for t in sorted(points) if status.percent >= t]
            if not crossed:
                continue
            # Only the highest new point is sent, so a big jump doesn't send three emails at once.
            async with self.db.sessionmaker() as session:
                done = set((await session.execute(
                    select(BudgetAlert.threshold).where(
                        BudgetAlert.budget_id == budget.id, BudgetAlert.period_start == status.period_start,
                    )
                )).scalars())
            new = [t for t in crossed if t not in done]
            if not new:
                continue
            top = max(new)
            alert = await self._claim(budget, status, new, top)
            if alert is None:
                continue   # another process got there first
            message = self.message_for(budget, status, top)
            alert.deliveries = await self.send(budget, message)
            async with self.db.sessionmaker() as session:
                row = await session.get(BudgetAlert, alert.id)
                row.deliveries = alert.deliveries
                session.add(RouterEvent(
                    kind="budget_alert",
                    project=budget.target if budget.scope == "project" else None,
                    message=message.title,
                    details={
                        "budget_id": budget.id, "scope": budget.scope, "target": budget.target,
                        "threshold": top, "percent": round(status.percent, 1),
                        "spend_aud": f"{status.spend_aud:.2f}", "limit_aud": f"{budget.limit_aud:.2f}",
                        "action": budget.action if top >= 100 else None, "deliveries": alert.deliveries,
                    },
                ))
                await session.commit()
            sent.append(alert)
        return sent

    async def _claim(self, budget: BudgetSnapshot, status: BudgetStatus, points: list[int], top: int) -> BudgetAlert | None:
        """Saves the alert rows before sending, so two processes never send the same alert.
        Skipped lower points are saved too, marked as covered by the higher one."""
        async with self.db.sessionmaker() as session:
            main = None
            for t in points:
                row = BudgetAlert(
                    budget_id=budget.id, period_start=status.period_start, threshold=t,
                    spend_aud=status.spend_aud.quantize(CENT, ROUND_HALF_UP), limit_aud=budget.limit_aud,
                    deliveries={} if t == top else {"skipped": f"covered by the {top}% alert"},
                )
                session.add(row)
                if t == top:
                    main = row
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                return None
            return main

    async def run_forever(self) -> None:
        interval = self.settings.budget_check_seconds
        while True:
            try:
                await self.check_all()
            except Exception:
                log.exception("Budget check failed")
            await asyncio.sleep(interval)
