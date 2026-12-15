"""The heart of the proxy: pick the model, pass the request to Anthropic, stream the
answer back untouched, and log what it cost."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from thrift_ai.proxy.auth import authenticate_app
from thrift_ai.proxy.errors import anthropic_error
from thrift_ai.proxy.recorder import Attribution, RoutingInfo, record_event, record_request
from thrift_ai.routing import compat
from thrift_ai.routing.catalog import HAIKU, next_tier
from thrift_ai.routing.router import RoutingDecision, short_name
from thrift_ai.usage import ResponseSummary, StreamTracker, Usage, summarize_json_response

router = APIRouter()

# Request headers passed on to Anthropic. Everything else (including the app's own key)
# is dropped; the proxy adds the company's real key itself.
FORWARDED_REQUEST_HEADERS = ("anthropic-version", "anthropic-beta", "content-type")

# Response headers passed back to the app, so SDK retries and rate-limit handling keep working.
FORWARDED_RESPONSE_HEADERS = ("content-type", "request-id", "retry-after", "x-should-retry")
FORWARDED_RESPONSE_PREFIXES = ("anthropic-",)

USER_HEADER = "x-thrift-user"
FEATURE_HEADER = "x-thrift-feature"
REQUEST_ID_HEADER = "x-thrift-request-id"

# Upstream answers that mean "a bigger model might do better" (non-streamed requests only).
RETRYABLE_STATUS = (500, 529)


def _upstream_headers(request: Request) -> dict[str, str]:
    headers = {
        name: value
        for name in FORWARDED_REQUEST_HEADERS
        if (value := request.headers.get(name)) is not None
    }
    headers.setdefault("anthropic-version", "2023-06-01")
    headers["content-type"] = "application/json"
    headers["x-api-key"] = request.app.state.settings.anthropic_api_key
    # Ask for uncompressed bodies so the stream can be read as it passes through.
    headers["accept-encoding"] = "identity"
    return headers


def _header_safe(value: str | None) -> str:
    # HTTP headers must be plain ASCII.
    return (value or "").replace("→", "->").encode("ascii", "replace").decode()[:500]


def _response_headers(upstream: httpx.Response, request_id: str, decision: RoutingDecision | None) -> dict[str, str]:
    headers = {
        name: value
        for name, value in upstream.headers.items()
        if name.lower() in FORWARDED_RESPONSE_HEADERS
        or name.lower().startswith(FORWARDED_RESPONSE_PREFIXES)
    }
    headers[REQUEST_ID_HEADER] = request_id
    if decision is not None:
        headers["x-thrift-model"] = _header_safe(decision.model)
        headers["x-thrift-task-type"] = _header_safe(decision.task_type)
        headers["x-thrift-routing"] = _header_safe(decision.method)
        headers["x-thrift-routing-reason"] = _header_safe(decision.reason)
    return headers


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _routing_info(decision: RoutingDecision, *, reason_suffix: str = "", escalated_from: str | None = None) -> RoutingInfo:
    return RoutingInfo(
        task_type=decision.task_type,
        method=decision.method,
        reason=decision.reason + reason_suffix,
        tag_mismatch=decision.tag_mismatch,
        escalated_from_model=escalated_from,
    )


def _wants_json(payload: dict[str, Any]) -> bool:
    fmt = (payload.get("output_config") or {}).get("format")
    return isinstance(fmt, dict) and fmt.get("type") == "json_schema"


def _failure_reason(status: int, body: bytes, payload: dict[str, Any]) -> str | None:
    """Why a non-streamed answer clearly failed, or None if it looks fine."""
    if status in RETRYABLE_STATUS:
        return f"Anthropic error {status}"
    if status != 200:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if data.get("stop_reason") == "refusal":
        return "the model declined"
    if _wants_json(payload):
        text = next((b.get("text") for b in data.get("content") or [] if b.get("type") == "text"), None)
        try:
            json.loads(text or "")
        except ValueError:
            return "the answer wasn't valid JSON"
    return None


@router.post("/v1/messages")
async def create_message(request: Request) -> Response:
    api_key = await authenticate_app(request)
    if api_key is None:
        return anthropic_error(401, "authentication_error", "Missing or invalid Thrift API key.")

    raw_body = await request.body()
    try:
        payload = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError):
        return anthropic_error(400, "invalid_request_error", "Request body must be valid JSON.")
    if not isinstance(payload, dict):
        return anthropic_error(400, "invalid_request_error", "Request body must be a JSON object.")

    state = request.app.state
    request_id = str(uuid.uuid4())
    requested_model = payload.get("model") if isinstance(payload.get("model"), str) else None
    is_stream = payload.get("stream") is True
    feature = request.headers.get(FEATURE_HEADER)
    attribution = Attribution(
        api_key_id=api_key.id,
        project=api_key.project,
        team=api_key.team,
        user_id=request.headers.get(USER_HEADER),
        feature=feature,
    )
    upstream_headers = _upstream_headers(request)
    url = f"{state.settings.anthropic_base_url.rstrip('/')}/v1/messages"
    started = time.monotonic()

    # A used-up budget can block the request or move it to the cheapest model.
    enforcement = await state.budgets.enforcement(team=api_key.team, project=api_key.project)
    if enforcement is not None and enforcement.action == "block":
        await record_request(
            state.db, request_id=request_id, attribution=attribution, requested_model=requested_model,
            sent_model=requested_model, is_stream=is_stream, status_code=403, latency_ms=_elapsed_ms(started),
            summary=ResponseSummary(Usage(), error_type="budget_blocked"),
            routing=RoutingInfo(method="budget", reason=f"Blocked: {enforcement.budget.label} is over its monthly budget"),
        )
        # 403 rather than 429, so SDKs don't keep retrying a request that can't succeed.
        response = anthropic_error(403, "permission_error", enforcement.message)
        response.headers[REQUEST_ID_HEADER] = request_id
        response.headers["x-thrift-budget"] = "blocked"
        return response

    decision = await state.router.decide(
        payload, project=api_key.project, tag=feature,
        budget_model=HAIKU if enforcement is not None else None,
        budget_reason=enforcement.message if enforcement is not None else "",
    )

    # Thrift's own Haiku check is logged separately as router overhead.
    if decision.judge_call is not None:
        jc = decision.judge_call
        await record_request(
            state.db,
            request_id=str(uuid.uuid4()),
            kind="router",
            parent_request_id=request_id,
            attribution=Attribution(api_key.id, api_key.project, api_key.team, None, "thrift-router"),
            requested_model=jc.model,
            sent_model=jc.model,
            is_stream=False,
            status_code=jc.status_code,
            latency_ms=jc.latency_ms,
            summary=ResponseSummary(usage=jc.usage or Usage(), model=jc.model, error_type=jc.error),
        )

    body = raw_body if decision.payload is payload else json.dumps(decision.payload).encode()

    async def record(status_code: int, summary: ResponseSummary, *, rid: str = request_id,
                     sent_model: str = decision.model, routing: RoutingInfo | None = None) -> None:
        await record_request(
            state.db,
            request_id=rid,
            attribution=attribution,
            requested_model=requested_model,
            sent_model=sent_model,
            is_stream=is_stream,
            status_code=status_code,
            latency_ms=_elapsed_ms(started),
            summary=summary,
            routing=routing or _routing_info(decision),
        )

    upstream_request = state.http.build_request("POST", url, content=body, headers=upstream_headers)
    try:
        upstream = await state.http.send(upstream_request, stream=True)
    except httpx.TimeoutException:
        await record(504, ResponseSummary(Usage(), error_type="upstream_timeout"))
        return anthropic_error(504, "api_error", "Timed out waiting for Anthropic.")
    except httpx.HTTPError:
        await record(502, ResponseSummary(Usage(), error_type="upstream_unreachable"))
        return anthropic_error(502, "api_error", "Could not reach Anthropic.")

    is_event_stream = upstream.headers.get("content-type", "").startswith("text/event-stream")

    if upstream.status_code == 200 and is_event_stream:
        headers = _response_headers(upstream, request_id, decision)
        tracker = StreamTracker()

        async def relay():
            try:
                async for chunk in upstream.aiter_bytes():
                    tracker.feed(chunk)
                    yield chunk
            except httpx.HTTPError:
                tracker.summary.error_type = tracker.summary.error_type or "upstream_disconnected"
            except asyncio.CancelledError:
                # The app hung up mid-answer. Anthropic still bills what it generated so far.
                tracker.summary.error_type = tracker.summary.error_type or "client_disconnected"
                raise
            finally:
                await upstream.aclose()
                # Shielded so the log row is still written if the app disconnected.
                await asyncio.shield(record(200, tracker.summary))

        return StreamingResponse(relay(), status_code=200, headers=headers)

    try:
        content = await upstream.aread()
    finally:
        await upstream.aclose()

    failure = _failure_reason(upstream.status_code, content, decision.payload)
    bigger = next_tier(decision.model) if decision.routed else None
    if failure and bigger and state.settings.escalation_enabled and not is_stream:
        return await _escalate(
            request, decision, content, upstream, failure, bigger, record, url, upstream_headers,
            request_id, api_key.project,
        )

    await record(upstream.status_code, summarize_json_response(content))
    return Response(content=content, status_code=upstream.status_code,
                    headers=_response_headers(upstream, request_id, decision))


async def _escalate(request, decision, first_content, first_upstream, failure, bigger, record, url,
                    upstream_headers, request_id, project) -> Response:
    """Retry once on the next bigger model. Both attempts are logged, because both cost money."""
    state = request.app.state
    first_model = decision.model
    await record(
        first_upstream.status_code, summarize_json_response(first_content), rid=str(uuid.uuid4()),
        routing=_routing_info(decision, reason_suffix=f" (failed: {failure}; retried on {short_name(bigger)})"),
    )
    try:
        retry_payload = compat.adapt(decision.payload, bigger).payload
    except compat.Incompatible:
        retry_payload = None
    if retry_payload is None:
        return Response(content=first_content, status_code=first_upstream.status_code,
                        headers=_response_headers(first_upstream, request_id, decision))

    decision.model = bigger
    decision.method = "escalated"
    decision.reason = f"{short_name(first_model)} failed ({failure}) → retried on {short_name(bigger)}"
    try:
        upstream = await state.http.post(url, content=json.dumps(retry_payload).encode(), headers=upstream_headers)
    except httpx.HTTPError:
        await record(502, ResponseSummary(Usage(), error_type="upstream_unreachable"),
                     sent_model=bigger, routing=_routing_info(decision, escalated_from=first_model))
        return Response(content=first_content, status_code=first_upstream.status_code,
                        headers=_response_headers(first_upstream, request_id, decision))

    await record(upstream.status_code, summarize_json_response(upstream.content),
                 sent_model=bigger, routing=_routing_info(decision, escalated_from=first_model))
    await record_event(
        state.db, kind="escalation", project=project,
        message=f"{short_name(first_model)} → {short_name(bigger)}: {failure}",
        details={"request_id": request_id, "from": first_model, "to": bigger, "task_type": decision.task_type},
    )
    if upstream.status_code == 200:
        await state.router.remember_conversation(decision.conversation_key, project, bigger, decision.task_type)
    return Response(content=upstream.content, status_code=upstream.status_code,
                    headers=_response_headers(upstream, request_id, decision))


@router.post("/v1/messages/count_tokens")
async def count_tokens(request: Request) -> Response:
    """Free endpoint, passed straight through and not logged."""
    if await authenticate_app(request) is None:
        return anthropic_error(401, "authentication_error", "Missing or invalid Thrift API key.")
    state = request.app.state
    try:
        upstream = await state.http.post(
            f"{state.settings.anthropic_base_url.rstrip('/')}/v1/messages/count_tokens",
            content=await request.body(),
            headers=_upstream_headers(request),
        )
    except httpx.HTTPError:
        return anthropic_error(502, "api_error", "Could not reach Anthropic.")
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=_response_headers(upstream, str(uuid.uuid4()), None),
    )
