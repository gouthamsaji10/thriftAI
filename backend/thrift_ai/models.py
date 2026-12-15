"""Database tables."""

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, Text, UniqueConstraint, false, true
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class ApiKey(Base):
    """A Thrift key that an app uses instead of the company's real Anthropic key.

    Each key belongs to one project and team, which is how spend gets attributed.
    Only a SHA-256 hash of the key is stored.
    """

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))
    key_prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    project: Mapped[str] = mapped_column(String(200), index=True)
    team: Mapped[str] = mapped_column(String(200), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RequestLog(Base):
    """One row per request that passed through the proxy."""

    __tablename__ = "request_logs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    # Who sent it
    api_key_id: Mapped[int | None] = mapped_column(ForeignKey("api_keys.id"), nullable=True, index=True)
    project: Mapped[str | None] = mapped_column(String(200), index=True)
    team: Mapped[str | None] = mapped_column(String(200), index=True)
    user_id: Mapped[str | None] = mapped_column(String(200), index=True)
    feature: Mapped[str | None] = mapped_column(String(200), index=True)

    # What happened
    requested_model: Mapped[str | None] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(100), index=True)
    is_stream: Mapped[bool] = mapped_column(Boolean, default=False)
    status_code: Mapped[int] = mapped_column(Integer)
    stop_reason: Mapped[str | None] = mapped_column(String(50))
    error_type: Mapped[str | None] = mapped_column(String(100))
    latency_ms: Mapped[int] = mapped_column(Integer)

    # Usage, exactly as Anthropic reported it
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_5m_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_1h_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    web_search_requests: Mapped[int] = mapped_column(Integer, default=0)
    speed: Mapped[str | None] = mapped_column(String(20))
    inference_geo: Mapped[str | None] = mapped_column(String(20))

    # Cost in USD. NULL when the model isn't in the price table yet.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)
    # What the same tokens would have cost on the model the app asked for.
    # cost_usd vs baseline_cost_usd is the saving (or extra spend) from routing.
    baseline_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)

    # "app" for the app's own requests, "router" for Thrift's own Haiku checks (overhead).
    kind: Mapped[str] = mapped_column(String(20), default="app", server_default="app", index=True)

    # Routing decision
    task_type: Mapped[str | None] = mapped_column(String(100), index=True)
    routing_method: Mapped[str | None] = mapped_column(String(50))
    routing_reason: Mapped[str | None] = mapped_column(Text)
    tag_mismatch: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    escalated_from_model: Mapped[str | None] = mapped_column(String(100))
    # Groups the router's own check with the app request it was made for.
    parent_request_id: Mapped[str | None] = mapped_column(String(36), index=True)


class TaskType(Base):
    """A kind of task, and the model the router sends it to."""

    __tablename__ = "task_types"

    slug: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(100))
    # "builtin" ships with Thrift AI; "discovered" was found by the router at runtime.
    source: Mapped[str] = mapped_column(String(20), default="builtin")
    # For discovered types: words that identify them, so the rules recognise them next time.
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ProjectSettings(Base):
    """Per-project routing settings. A project with no row uses automatic routing."""

    __tablename__ = "project_settings"

    project: Mapped[str] = mapped_column(String(200), primary_key=True)
    # When locked, every request from the project goes to locked_model and routing is off.
    lock_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    locked_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ConversationRoute(Base):
    """Remembers which model a conversation is on, so follow-up turns stay on it
    (consistent answers, and the prompt cache keeps working)."""

    __tablename__ = "conversation_routes"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    project: Mapped[str | None] = mapped_column(String(200))
    model: Mapped[str] = mapped_column(String(100))
    task_type: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class RouterEvent(Base):
    """Things the CTO should be told about: new task types, lock changes, escalations.
    The live feed in step 3 reads from here."""

    __tablename__ = "router_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    kind: Mapped[str] = mapped_column(String(50), index=True)
    project: Mapped[str | None] = mapped_column(String(200), index=True)
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Budget(Base):
    """A monthly spending limit for one team or one project.

    The limit is set in Australian dollars. Spend is stored in US dollars (what Anthropic
    bills) and converted at the current rate when the two are compared.
    """

    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("scope", "target", "period", name="uq_budget_scope_target_period"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # "team" or "project"
    scope: Mapped[str] = mapped_column(String(20))
    # The team or project name, exactly as on its API keys.
    target: Mapped[str] = mapped_column(String(200), index=True)
    # Only "monthly" for now; the column leaves room for other periods later.
    period: Mapped[str] = mapped_column(String(20), default="monthly", server_default="monthly")
    limit_aud: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    # Percentages of the limit that send an alert, e.g. [80, 100].
    thresholds: Mapped[list[int]] = mapped_column(JSON, default=list)
    # What happens once the limit is reached: "warn" (default), "downgrade" or "block".
    action: Mapped[str] = mapped_column(String(20), default="warn", server_default="warn")
    # Who hears about it: email addresses, and named Slack/Teams channels from the settings.
    emails: Mapped[list[str]] = mapped_column(JSON, default=list)
    slack_channels: Mapped[list[str]] = mapped_column(JSON, default=list)
    teams_channels: Mapped[list[str]] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    # Who made and last changed it. Always the dashboard admin today; the names make room
    # for CTO, manager and employee logins later.
    created_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class BudgetAlert(Base):
    """One alert that was sent. The unique key makes each threshold alert once a month."""

    __tablename__ = "budget_alerts"
    __table_args__ = (
        UniqueConstraint("budget_id", "period_start", "threshold", name="uq_budget_alert_once"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    budget_id: Mapped[int] = mapped_column(ForeignKey("budgets.id", ondelete="CASCADE"), index=True)
    # First day of the budget month (local time zone) this alert belongs to.
    period_start: Mapped[date] = mapped_column(Date)
    threshold: Mapped[int] = mapped_column(Integer)
    spend_aud: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    limit_aud: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    # Delivery result per channel, e.g. {"email:resend": "sent", "slack:eng": "error: 404"}.
    deliveries: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
