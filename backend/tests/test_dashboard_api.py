"""The endpoints the dashboard reads from."""

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal


def _body(text, model="claude-opus-5-5", **extra):
    return {"model": model, "max_tokens": 200, "messages": [{"role": "user", "content": text}], **extra}


async def test_timeseries_buckets_by_local_day(client, api_key, admin_headers):
    await client.post("/v1/messages", json=_body("Translate 'hi' into French"), headers={"x-api-key": api_key})
    await client.post("/v1/messages", json=_body("Write a Python function ```def f(): pass```"), headers={"x-api-key": api_key})

    r = await client.get("/api/usage/timeseries?bucket=day&tz=Australia/Melbourne&split_by=model", headers=admin_headers)
    assert r.status_code == 200
    data = r.json()
    points = data["points"]
    assert 30 <= len(points) <= 32                     # last 30 days, empty days filled in
    assert all(p["start"].endswith(("+11:00", "+10:00")) for p in points)
    today = points[-1]
    assert today["requests"] == 2
    assert set(today["split"]) == {"claude-haiku-5-5", "claude-opus-5-5"}
    assert Decimal(today["cost_usd"]) == sum(Decimal(v) for v in today["split"].values())
    assert Decimal(today["savings_usd"]) == Decimal(today["baseline_cost_usd"]) - Decimal(today["cost_usd"])


async def test_timeseries_hourly_and_validation(client, api_key, admin_headers):
    await client.post("/v1/messages", json=_body("Translate 'hi' into French"), headers={"x-api-key": api_key})
    since = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    r = await client.get("/api/usage/timeseries", params={"bucket": "hour", "since": since}, headers=admin_headers)
    points = r.json()["points"]
    assert 5 <= len(points) <= 7
    assert sum(p["requests"] for p in points) == 1
    bad = await client.get("/api/usage/timeseries?tz=Mars/Olympus", headers=admin_headers)
    assert bad.status_code == 400
    assert (await client.get("/api/usage/timeseries")).status_code == 401


async def test_live_feed_streams_new_requests_and_events(proxy_app, client, api_key, admin_headers):
    import asyncio

    import httpx

    from thrift_ai.proxy import reports

    reports.LIVE_POLL_SECONDS = 0.05

    async def read_feed():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy_app), base_url="http://t") as c:
            r = await c.get("/api/live?duration=0.6", headers=admin_headers)
            return r.text

    feed_task = asyncio.create_task(read_feed())
    await asyncio.sleep(0.15)
    await client.post("/v1/messages", json=_body("Translate 'bye' into Italian"), headers={"x-api-key": api_key})
    await client.put("/api/projects/support-bot/lock", json={"enabled": True, "model": "claude-opus-5-5"},
                     headers=admin_headers)
    text = await feed_task

    events = []
    for block in text.split("\n\n"):
        lines = dict(l.split(": ", 1) for l in block.splitlines() if l.startswith(("event: ", "data: ")))
        if "event" in lines:
            events.append((lines["event"], json.loads(lines["data"])))
    kinds = [k for k, _ in events]
    assert "request" in kinds and "event" in kinds
    req = next(d for k, d in events if k == "request")
    assert req["task_type"] == "translation" and req["model"] == "claude-haiku-5-5"
    ev = next(d for k, d in events if k == "event")
    assert ev["kind"] == "lock_changed"
    # each request appears only once
    ids = [d["id"] for k, d in events if k == "request"]
    assert len(ids) == len(set(ids))


async def test_api_keys_can_be_managed(client, admin_headers):
    r = await client.post("/api/keys", json={"name": "Coder", "project": "code-review", "team": "eng"},
                          headers=admin_headers)
    assert r.status_code == 201
    created = r.json()
    raw = created["key"]
    assert raw.startswith("thr_") and created["active"]

    ok = await client.post("/v1/messages", json=_body("Translate 'hi' into French"), headers={"x-api-key": raw})
    assert ok.status_code == 200

    listed = (await client.get("/api/keys", headers=admin_headers)).json()["keys"]
    assert any(k["id"] == created["id"] and "key" not in k for k in listed)   # never shown again

    assert (await client.post(f"/api/keys/{created['id']}/revoke", headers=admin_headers)).json()["active"] is False
    assert (await client.post("/v1/messages", json=_body("hi"), headers={"x-api-key": raw})).status_code == 401
    assert (await client.post(f"/api/keys/{created['id']}/revoke", headers=admin_headers)).status_code == 404
    bad = await client.post("/api/keys", json={"name": " ", "project": "p", "team": "t"}, headers=admin_headers)
    assert bad.status_code == 400


async def test_fx_rate_live_and_fallback(proxy_app, client, admin_headers):
    import httpx

    from thrift_ai.fx import FxRates

    # The test network can't reach the rate service: falls back to the configured rate.
    data = (await client.get("/api/fx", headers=admin_headers)).json()
    assert data["source"] == "fallback" and data["usd_to_aud"] == "1.5"

    def fake(request):
        return httpx.Response(200, json={"date": "2026-12-14", "rates": {"AUD": 1.5321}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as http:
        rate = await FxRates(http, proxy_app.state.settings).get()
    assert rate.source == "ecb" and str(rate.usd_to_aud) == "1.5321" and rate.as_of == "2026-12-14"


async def test_lock_estimate_before_locking(client, api_key, admin_headers):
    await client.post("/v1/messages", json=_body("Translate 'hi' into French"), headers={"x-api-key": api_key})
    r = await client.get("/api/projects/support-bot/lock/estimate?model=claude-opus-5-5", headers=admin_headers)
    assert r.status_code == 200
    data = r.json()
    assert "not recommended" in data["warning"]
    # The translation went to Haiku; on Opus the same request costs more.
    assert Decimal(data["estimated_30d_cost_locked_usd"]) > Decimal(data["estimated_30d_cost_now_usd"]) > 0
    lock = (await client.get("/api/projects/support-bot/lock", headers=admin_headers)).json()
    assert lock["lock_enabled"] is False            # estimating doesn't lock anything
    bad = await client.get("/api/projects/support-bot/lock/estimate?model=gpt-9", headers=admin_headers)
    assert bad.status_code == 400
