"""End-to-end routing through the proxy, with the mock playing Anthropic and Haiku."""

import json
from decimal import Decimal

from sqlalchemy import select

from thrift_ai.models import RequestLog, RouterEvent, TaskType


def _body(text, model="claude-opus-5-5", **extra):
    return {"model": model, "max_tokens": 300, "messages": [{"role": "user", "content": text}], **extra}


async def _logs(app, kind="app"):
    async with app.state.db.sessionmaker() as s:
        return list((await s.execute(select(RequestLog).where(RequestLog.kind == kind))).scalars())


async def _events(app):
    async with app.state.db.sessionmaker() as s:
        return list((await s.execute(select(RouterEvent).order_by(RouterEvent.id))).scalars())


async def test_confident_rules_route_without_haiku(client, api_key, proxy_app):
    r = await client.post("/v1/messages", json=_body("Translate 'thank you very much' into French"),
                          headers={"x-api-key": api_key})
    assert r.status_code == 200
    assert r.json()["model"] == "claude-haiku-5-5"
    assert r.headers["x-thrift-model"] == "claude-haiku-5-5"
    assert r.headers["x-thrift-task-type"] == "translation"
    assert r.headers["x-thrift-routing"] == "rules"

    [log] = await _logs(proxy_app)
    assert (log.requested_model, log.model, log.task_type) == ("claude-opus-5-5", "claude-haiku-5-5", "translation")
    # Same tokens on Opus would have cost more: that's the saving
    assert Decimal(log.baseline_cost_usd) > Decimal(log.cost_usd)
    assert await _logs(proxy_app, "router") == []


async def test_tag_and_rules_agree(client, api_key):
    r = await client.post("/v1/messages", json=_body("Summarise this thread into key points please"),
                          headers={"x-api-key": api_key, "x-thrift-feature": "ticket-summary"})
    assert r.headers["x-thrift-routing"] == "rules+tag"
    assert r.headers["x-thrift-model"] == "claude-sonnet-5-5"


async def test_tag_mismatch_is_settled_by_haiku_and_logged(client, api_key, proxy_app):
    # Tag says translation, the text is clearly code; the mock judge says coding.
    text = "Fix this Python bug: ```def f(): retrun 1``` [mock:judge:coding:hard]"
    r = await client.post("/v1/messages", json=_body(text, model="claude-haiku-5-5"),
                          headers={"x-api-key": api_key, "x-thrift-feature": "translation"})
    assert r.headers["x-thrift-routing"] == "haiku"
    assert r.headers["x-thrift-model"] == "claude-opus-5-5"
    [log] = await _logs(proxy_app)
    assert log.tag_mismatch and log.task_type == "coding"
    [check] = await _logs(proxy_app, "router")
    assert check.parent_request_id == log.id and check.model == "claude-haiku-5-5"
    assert check.feature == "thrift-router" and check.cost_usd > 0


async def test_new_task_type_is_created_live_and_announced(client, api_key, proxy_app, admin_headers):
    text = "Draw our onboarding as a mermaid flowchart [mock:judge:new:Diagram creation:medium]"
    r = await client.post("/v1/messages", json=_body("Hmm, " + text), headers={"x-api-key": api_key})
    assert r.headers["x-thrift-routing"] == "haiku-new"
    assert r.headers["x-thrift-task-type"] == "diagram-creation"
    assert r.headers["x-thrift-model"] == "claude-sonnet-5-5"   # medium -> Sonnet

    async with proxy_app.state.db.sessionmaker() as s:
        row = await s.get(TaskType, "diagram-creation")
    assert row.source == "discovered" and row.model == "claude-sonnet-5-5"
    events = await _events(proxy_app)
    assert events[-1].kind == "new_task_type"
    assert "Diagram creation" in events[-1].message

    # Next time the keywords recognise it straight away: no second Haiku check.
    proxy_app.state.router.invalidate_cache()
    r2 = await client.post("/v1/messages", json=_body("Please make a diagram creation of the billing flow"),
                           headers={"x-api-key": api_key})
    assert r2.headers["x-thrift-task-type"] == "diagram-creation"
    assert r2.headers["x-thrift-routing"] == "rules"
    assert len(await _logs(proxy_app, "router")) == 1

    feed = (await client.get("/api/events", headers=admin_headers)).json()["events"]
    assert feed[0]["kind"] == "new_task_type"


async def test_haiku_failure_falls_back_to_sonnet(client, api_key, proxy_app):
    r = await client.post("/v1/messages", json=_body("Can you take a look at this? [mock:judge:fail]"),
                          headers={"x-api-key": api_key})
    assert r.status_code == 200
    assert r.headers["x-thrift-routing"] == "fallback"
    assert r.headers["x-thrift-model"] == "claude-sonnet-5-5"
    [check] = await _logs(proxy_app, "router")
    assert check.status_code == 500


async def test_project_lock_overrides_routing_and_warns(client, api_key, proxy_app, admin_headers):
    r = await client.put("/api/projects/support-bot/lock", json={"enabled": True, "model": "claude-opus-5-5"},
                         headers=admin_headers)
    assert r.status_code == 200
    data = r.json()
    assert data["lock_enabled"] and "not recommended" in data["warning"]

    r = await client.post("/v1/messages", json=_body("Translate 'hello' into German", model="claude-haiku-5-5"),
                          headers={"x-api-key": api_key})
    assert r.headers["x-thrift-routing"] == "lock"
    assert r.json()["model"] == "claude-opus-5-5"

    r = await client.put("/api/projects/support-bot/lock", json={"enabled": False}, headers=admin_headers)
    assert r.json()["warning"] is None
    kinds = [e.kind for e in await _events(proxy_app)]
    assert kinds.count("lock_changed") == 2

    bad = await client.put("/api/projects/support-bot/lock", json={"enabled": True, "model": "gpt-9"},
                           headers=admin_headers)
    assert bad.status_code == 400


async def test_lock_warning_estimates_cost_impact(client, api_key, admin_headers):
    await client.post("/v1/messages", json=_body("Translate 'good night' into Italian"), headers={"x-api-key": api_key})
    data = (await client.put("/api/projects/support-bot/lock", json={"enabled": True, "model": "claude-opus-5-5"},
                             headers=admin_headers)).json()
    assert Decimal(data["estimated_30d_cost_locked_usd"]) > Decimal(data["estimated_30d_cost_now_usd"]) > 0


async def test_conversation_stays_on_its_model_and_only_moves_up(client, api_key):
    first = [{"role": "user", "content": "Summarise this meeting transcript into key points"}]
    r1 = await client.post("/v1/messages", json={"model": "claude-opus-5-5", "max_tokens": 200, "messages": first},
                           headers={"x-api-key": api_key})
    assert r1.headers["x-thrift-model"] == "claude-sonnet-5-5"

    follow_up = first + [
        {"role": "assistant", "content": "Here are the key points..."},
        {"role": "user", "content": "Translate that into Spanish"},   # an easier task
    ]
    r2 = await client.post("/v1/messages", json={"model": "claude-opus-5-5", "max_tokens": 200, "messages": follow_up},
                           headers={"x-api-key": api_key})
    assert r2.headers["x-thrift-routing"] == "conversation"
    assert r2.headers["x-thrift-model"] == "claude-sonnet-5-5"     # didn't drop to Haiku

    harder = follow_up + [
        {"role": "assistant", "content": "Aquí están..."},
        {"role": "user", "content": "Now write a Python script that implements this ```def run(): pass```"},
    ]
    r3 = await client.post("/v1/messages", json={"model": "claude-opus-5-5", "max_tokens": 200, "messages": harder},
                           headers={"x-api-key": api_key})
    assert r3.headers["x-thrift-routing"] == "conversation-upgrade"
    assert r3.headers["x-thrift-model"] == "claude-opus-5-5"


async def test_refusal_on_cheap_model_escalates_once(client, api_key, proxy_app):
    text = "Classify the sentiment of this review as positive or negative: meh [mock:refuse:claude-haiku-5-5]"
    r = await client.post("/v1/messages", json=_body(text), headers={"x-api-key": api_key})
    assert r.status_code == 200
    assert r.json()["model"] == "claude-sonnet-5-5"
    assert r.headers["x-thrift-routing"] == "escalated"

    logs = await _logs(proxy_app)
    assert len(logs) == 2   # both attempts cost money, both are logged
    first = next(l for l in logs if l.model == "claude-haiku-5-5")
    final = next(l for l in logs if l.model == "claude-sonnet-5-5")
    assert first.stop_reason == "refusal" and "retried on Sonnet" in first.routing_reason
    assert final.escalated_from_model == "claude-haiku-5-5"
    assert final.id == r.headers["x-thrift-request-id"]
    assert (await _events(proxy_app))[-1].kind == "escalation"


async def test_overloaded_cheap_model_escalates(client, api_key):
    text = "Classify this ticket's priority [mock:error:529:claude-haiku-5-5]"
    r = await client.post("/v1/messages", json=_body(text), headers={"x-api-key": api_key})
    assert r.status_code == 200 and r.json()["model"] == "claude-sonnet-5-5"


async def test_forced_tool_choice_keeps_the_requested_model(client, api_key):
    body = _body("Summarise this document into key points", model="claude-haiku-4-5",
                 tools=[{"name": "save", "input_schema": {"type": "object"}}],
                 tool_choice={"type": "tool", "name": "save"})
    r = await client.post("/v1/messages", json=body, headers={"x-api-key": api_key})
    assert r.headers["x-thrift-model"] == "claude-haiku-4-5"
    assert "kept" in r.headers["x-thrift-routing-reason"]


async def test_streaming_is_routed_too(client, api_key):
    r = await client.post("/v1/messages", json=_body("Translate 'cheers' into Dutch", stream=True),
                          headers={"x-api-key": api_key})
    events = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")]
    assert events[0]["message"]["model"] == "claude-haiku-5-5"
    assert r.headers["x-thrift-model"] == "claude-haiku-5-5"


async def test_task_type_model_can_be_changed(client, api_key, admin_headers, proxy_app):
    r = await client.patch("/api/task-types/translation", json={"model": "claude-sonnet-5-5"}, headers=admin_headers)
    assert r.status_code == 200 and r.json()["model"] == "claude-sonnet-5-5"
    r = await client.post("/v1/messages", json=_body("Translate 'hi' into Hindi"), headers={"x-api-key": api_key})
    assert r.headers["x-thrift-model"] == "claude-sonnet-5-5"
    assert (await client.patch("/api/task-types/nope", json={"model": "claude-sonnet-5-5"},
                               headers=admin_headers)).status_code == 400
    listed = (await client.get("/api/task-types", headers=admin_headers)).json()["task_types"]
    assert len(listed) == 11


async def test_summary_reports_savings_and_router_overhead(client, api_key, admin_headers):
    await client.post("/v1/messages", json=_body("Translate 'thanks' into Korean"), headers={"x-api-key": api_key})
    await client.post("/v1/messages", json=_body("Hmm, what do you reckon? [mock:judge:chat:easy]"),
                      headers={"x-api-key": api_key})
    data = (await client.get("/api/usage/summary?group_by=project", headers=admin_headers)).json()
    [g] = data["groups"]
    assert g["requests"] == 2 and g["router_checks"] == 1
    assert Decimal(g["router_overhead_usd"]) > 0
    assert Decimal(g["savings_usd"]) == Decimal(g["baseline_cost_usd"]) - Decimal(g["cost_usd"])
    assert Decimal(data["total_savings_usd"]) > 0

    by_task = (await client.get("/api/usage/summary?group_by=task_type", headers=admin_headers)).json()
    assert {"translation", "chat"} <= {g["group"] for g in by_task["groups"]}
