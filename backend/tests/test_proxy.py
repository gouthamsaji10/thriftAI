import json
from decimal import Decimal

import pytest

from sqlalchemy import select

from thrift_ai.models import RequestLog
from thrift_ai.pricing import calculate_cost
from thrift_ai.usage import Usage


def _body(text="Summarise this please", model="claude-haiku-5-5", **extra):
    return {"model": model, "max_tokens": 200, "messages": [{"role": "user", "content": text}], **extra}


@pytest.fixture(autouse=True)
def routing_off(proxy_app):
    """These tests cover plain pass-through; routing has its own tests."""
    proxy_app.state.settings.routing_enabled = False


async def _logs(proxy_app) -> list[RequestLog]:
    async with proxy_app.state.db.sessionmaker() as session:
        return list((await session.execute(select(RequestLog))).scalars().all())


async def test_rejects_missing_or_bad_key(client):
    r = await client.post("/v1/messages", json=_body())
    assert r.status_code == 401
    assert r.json()["error"]["type"] == "authentication_error"
    r = await client.post("/v1/messages", json=_body(), headers={"x-api-key": "thr_wrong"})
    assert r.status_code == 401


async def test_forwards_request_and_logs_cost_with_attribution(client, api_key, proxy_app):
    r = await client.post(
        "/v1/messages",
        json=_body(),
        headers={"x-api-key": api_key, "x-thrift-user": "alice", "x-thrift-feature": "ticket-summary"},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["content"][0]["text"].startswith("[mock claude-haiku-5-5]")
    assert "x-thrift-request-id" in r.headers

    [log] = await _logs(proxy_app)
    assert log.id == r.headers["x-thrift-request-id"]
    assert (log.project, log.team, log.user_id, log.feature) == ("support-bot", "cx", "alice", "ticket-summary")
    assert log.model == "claude-haiku-5-5" and log.status_code == 200 and not log.is_stream
    assert log.input_tokens == data["usage"]["input_tokens"]
    assert log.output_tokens == data["usage"]["output_tokens"]
    expected = calculate_cost("claude-haiku-5-5", Usage(input_tokens=log.input_tokens, output_tokens=log.output_tokens))
    assert Decimal(log.cost_usd) == expected


async def test_app_key_is_replaced_with_company_key(proxy_app, api_key):
    import httpx

    seen = {}

    async def capture(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("x-api-key")
        seen["version"] = request.headers.get("anthropic-version")
        return httpx.Response(200, json={"model": "claude-haiku-5-5", "usage": {"input_tokens": 1, "output_tokens": 1}})

    proxy_app.state.http._transport = httpx.MockTransport(capture)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy_app), base_url="http://t") as c:
        await c.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    assert seen == {"key": "real-company-key", "version": "2023-06-01"}


async def test_streaming_is_passed_through_and_logged(client, api_key, proxy_app):
    r = await client.post("/v1/messages", json=_body(stream=True), headers={"x-api-key": api_key})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
    assert events[0]["type"] == "message_start" and events[-1]["type"] == "message_stop"
    final_output = next(e for e in events if e["type"] == "message_delta")["usage"]["output_tokens"]

    [log] = await _logs(proxy_app)
    assert log.is_stream and log.stop_reason == "end_turn"
    assert log.output_tokens == final_output
    assert log.input_tokens == events[0]["message"]["usage"]["input_tokens"]
    assert log.cost_usd is not None and log.cost_usd > 0


async def test_cache_hits_are_logged(client, api_key, proxy_app):
    await client.post("/v1/messages", json=_body("long doc [mock:cache]" + "x" * 400), headers={"x-api-key": api_key})
    [log] = await _logs(proxy_app)
    assert log.cache_read_tokens > 0


async def test_upstream_errors_are_passed_through_and_logged(client, api_key, proxy_app):
    r = await client.post("/v1/messages", json=_body("hi [mock:error:429]"), headers={"x-api-key": api_key})
    assert r.status_code == 429
    assert r.json()["error"]["type"] == "rate_limit_error"
    [log] = await _logs(proxy_app)
    assert log.status_code == 429 and log.error_type == "rate_limit_error"
    assert Decimal(log.cost_usd) == 0


async def test_unreachable_upstream_returns_502(proxy_app, api_key):
    import httpx

    def boom(request):
        raise httpx.ConnectError("no route")

    proxy_app.state.http._transport = httpx.MockTransport(boom)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy_app), base_url="http://t") as c:
        r = await c.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    assert r.status_code == 502
    [log] = await _logs(proxy_app)
    assert log.error_type == "upstream_unreachable"


async def test_invalid_json_body(client, api_key):
    r = await client.post("/v1/messages", content=b"{nope", headers={"x-api-key": api_key})
    assert r.status_code == 400


async def test_count_tokens_passthrough(client, api_key):
    r = await client.post(
        "/v1/messages/count_tokens",
        json={"model": "claude-haiku-5-5", "messages": [{"role": "user", "content": "hello"}]},
        headers={"x-api-key": api_key},
    )
    assert r.status_code == 200 and r.json()["input_tokens"] > 0


async def test_usage_summary_requires_admin(client):
    assert (await client.get("/api/usage/summary")).status_code == 401
    r = await client.get("/api/usage/summary", headers={"authorization": "Bearer wrong"})
    assert r.status_code == 401


async def test_usage_summary_groups_spend(client, api_key, admin_headers, proxy_app):
    from thrift_ai.keys import create_key

    async with proxy_app.state.db.sessionmaker() as session:
        _, other_key = await create_key(session, name="Coder", project="code-review", team="eng")

    await client.post("/v1/messages", json=_body(model="claude-opus-5-5"), headers={"x-api-key": other_key})
    await client.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    await client.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})

    r = await client.get("/api/usage/summary?group_by=project", headers=admin_headers)
    assert r.status_code == 200
    data = r.json()
    groups = {g["group"]: g for g in data["groups"]}
    assert groups["support-bot"]["requests"] == 2
    assert groups["code-review"]["requests"] == 1
    # Opus costs more, so it's listed first
    assert data["groups"][0]["group"] == "code-review"
    total = sum(Decimal(g["cost_usd"]) for g in data["groups"])
    assert Decimal(data["total_cost_usd"]) == total

    by_model = (await client.get("/api/usage/summary?group_by=model", headers=admin_headers)).json()
    assert {g["group"] for g in by_model["groups"]} == {"claude-opus-5-5", "claude-haiku-5-5"}

    recent = (await client.get("/api/requests?limit=2", headers=admin_headers)).json()["requests"]
    assert len(recent) == 2


async def test_revoked_key_stops_working(client, api_key, proxy_app):
    from thrift_ai.keys import find_active_key, revoke_key

    async with proxy_app.state.db.sessionmaker() as session:
        row = await find_active_key(session, api_key)
        assert await revoke_key(session, row.id)
    r = await client.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    assert r.status_code == 401
