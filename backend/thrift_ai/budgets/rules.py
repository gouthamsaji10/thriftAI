"""The fixed choices for budgets: alert points, actions and their warnings, budget months."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

SCOPES = ("team", "project")
PERIODS = ("monthly",)

# The alert points a manager can pick from (percent of the limit).
ALLOWED_THRESHOLDS = (50, 60, 70, 75, 80, 90, 100)
DEFAULT_THRESHOLDS = (80, 100)

WARN, DOWNGRADE, BLOCK = "warn", "downgrade", "block"
ACTIONS = (WARN, DOWNGRADE, BLOCK)
# When two budgets apply to one request (its team's and its project's), the strictest wins.
STRICTNESS = {WARN: 0, DOWNGRADE: 1, BLOCK: 2}


@dataclass(frozen=True)
class ActionInfo:
    value: str
    label: str
    summary: str
    recommended: bool
    warning: str | None


ACTION_INFO: dict[str, ActionInfo] = {
    WARN: ActionInfo(
        WARN, "Warn only",
        "Alerts are sent, and requests keep working exactly as before.",
        True, None,
    ),
    DOWNGRADE: ActionInfo(
        DOWNGRADE, "Switch to cheaper models",
        "Once the limit is reached, every request goes to Haiku, the cheapest model, until the month ends.",
        False,
        "Not recommended. Answer quality drops, often a lot, for harder work such as coding, multi-step "
        "reasoning and complex analysis: answers can be shallower, wrong or incomplete, and apps may "
        "behave differently than their builders tested. Automatic retry on a bigger model is turned off, "
        "and this also overrides any project lock. Requests that only a bigger model can handle are left "
        "on their model.",
    ),
    BLOCK: ActionInfo(
        BLOCK, "Block requests",
        "Once the limit is reached, every request is refused with an error until the month ends or the limit is raised.",
        False,
        "Not recommended. Every app and feature using this budget stops working the moment the limit is "
        "reached, including anything customers rely on, until the 1st of next month or until someone "
        "raises the limit. Apps see an error instead of an answer, and users of those apps are left "
        "without a response.",
    ),
}


def month_start(now: datetime, tz_name: str) -> date:
    """First day of the budget month that `now` falls in, in the budget time zone."""
    local = now.astimezone(ZoneInfo(tz_name))
    return local.date().replace(day=1)


def next_month(start: date) -> date:
    return date(start.year + (start.month == 12), start.month % 12 + 1, 1)


def local_midnight_utc(day: date, tz_name: str) -> datetime:
    return datetime.combine(day, time.min, tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)


def clean_thresholds(values: list[int] | None) -> list[int]:
    chosen = sorted(set(values or []))
    if not chosen:
        raise ValueError("Pick at least one alert point.")
    bad = [v for v in chosen if v not in ALLOWED_THRESHOLDS]
    if bad:
        allowed = ", ".join(f"{v}%" for v in ALLOWED_THRESHOLDS)
        raise ValueError(f"Alert points must be from: {allowed}.")
    return chosen
