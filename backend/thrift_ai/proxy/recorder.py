"""Saving one usage-log row per request."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from thrift_ai.db import Database
from thrift_ai.models import RequestLog, RouterEvent
from thrift_ai.pricing import calculate_cost
from thrift_ai.usage import ResponseSummary

log = logging.getLogger("thrift_ai.recorder")


@dataclass
class Attribution:
    """Who a request belongs to. Project and team come from the API key, so apps can't
    misreport them; user and feature are optional labels the app sends as headers."""

    api_key_id: int | None
    project: str | None
    team: str | None
    user_id: str | None
    feature: str | None


@dataclass
class RoutingInfo:
    task_type: str | None = None
    method: str | None = None
    reason: str | None = None
    tag_mismatch: bool = False
    escalated_from_model: str | None = None


async def record_request(
    db: Database,
    *,
    request_id: str,
    attribution: Attribution,
    requested_model: str | None,
    sent_model: str | None,
    is_stream: bool,
    status_code: int,
    latency_ms: int,
    summary: ResponseSummary,
    routing: RoutingInfo | None = None,
    kind: str = "app",
    parent_request_id: str | None = None,
) -> None:
    """Write the log row. A logging failure must never break the app's request, so errors
    are logged and swallowed."""
    usage = summary.usage
    model = summary.model or sent_model or requested_model
    routing = routing or RoutingInfo()
    row = RequestLog(
        id=request_id,
        kind=kind,
        parent_request_id=parent_request_id,
        api_key_id=attribution.api_key_id,
        project=attribution.project,
        team=attribution.team,
        user_id=attribution.user_id,
        feature=attribution.feature,
        requested_model=requested_model,
        model=model,
        is_stream=is_stream,
        status_code=status_code,
        stop_reason=summary.stop_reason,
        error_type=summary.error_type,
        latency_ms=latency_ms,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_write_5m_tokens=usage.cache_write_5m_tokens,
        cache_write_1h_tokens=usage.cache_write_1h_tokens,
        cache_read_tokens=usage.cache_read_tokens,
        web_search_requests=usage.web_search_requests,
        speed=usage.speed,
        inference_geo=usage.inference_geo,
        cost_usd=calculate_cost(model, usage),
        # The same tokens priced on the model the app asked for. Router overhead has no
        # baseline: without Thrift AI it wouldn't exist at all.
        baseline_cost_usd=calculate_cost(requested_model, usage) if kind == "app" else None,
        task_type=routing.task_type,
        routing_method=routing.method,
        routing_reason=routing.reason,
        tag_mismatch=routing.tag_mismatch,
        escalated_from_model=routing.escalated_from_model,
    )
    try:
        async with db.sessionmaker() as session:
            session.add(row)
            await session.commit()
    except Exception:
        log.exception("Failed to record request %s", request_id)


async def record_event(db: Database, *, kind: str, project: str | None, message: str, details: dict) -> None:
    try:
        async with db.sessionmaker() as session:
            session.add(RouterEvent(kind=kind, project=project, message=message, details=details))
            await session.commit()
    except Exception:
        log.exception("Failed to record %s event", kind)
