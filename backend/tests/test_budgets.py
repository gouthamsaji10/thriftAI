"""Budgets: settings API, alerts (once per month per point), and switch-to-Haiku / block."""

import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select

from thrift_ai.budgets.notify import AlertMessage, Notifier, parse_named_links
from thrift_ai.budgets.rules import local_midnight_utc, month_start, next_month
from thrift_ai.models import BudgetAlert, RequestLog, RouterEvent


# ----- helpers -------------------------------------------------------------------


class Outbox:
    """Stands in for Resend, Slack and Teams, and remembers what was sent."""

    def __init__(self, status: int = 200):
        self.sent: list[tuple[str, dict]] = []
        self.status = status

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.sent.append((str(request.url), json.loads(request.content)))
        return httpx.Response(self.status, json={"id": "x"})


@pytest.fixture
def outbox(proxy_app):
    """Points every alert channel at the outbox."""
    box = Outbox()
    settings = proxy_app.state.settings.model_copy(update={
        "resend_api_key": "re_test",
        "slack_webhooks": "eng=https://hooks.slack.test/eng",
        "teams_webhooks": "leads=https://teams.test/leads",
    })
    notifier = Notifier(httpx.AsyncClient(transport=httpx.MockTransport(box.handler)), settings)
    proxy_app.state.notifier = notifier
    proxy_app.state.budgets.notifier = notifier
    return box


async def spend(app, usd: str, *, team="cx", project="support-bot", when: datetime | None = None):
    async with app.state.db.sessionmaker() as s:
        s.add(RequestLog(
            id=str(uuid.uuid4()), created_at=when or datetime.now(timezone.utc), team=team, project=project,
            model="claude-sonnet-5-5", status_code=200, latency_ms=1, cost_usd=Decimal(usd), kind="app",
        ))
        await s.commit()
    app.state.budgets.invalidate()


async def make_budget(client, admin_headers, **fields):
    body = {"scope": "team", "target": "cx", "limit_aud": "15", **fields}
    r = await client.post("/api/budgets", json=body, headers=admin_headers)
    assert r.status_code == 201, r.text
    return r.json()


def _body(text="Translate 'hello' into French", model="claude-opus-5-5"):
    return {"model": model, "max_tokens": 100, "messages": [{"role": "user", "content": text}]}


# ----- budget months ---------------------------------------------------------------


def test_month_starts_at_midnight_melbourne_time():
    # 30 Nov 13:30 UTC is already 1 Dec 00:30 in Melbourne (UTC+11 in summer).
    assert month_start(datetime(2026, 11, 30, 13, 30, tzinfo=timezone.utc), "Australia/Melbourne") == date(2026, 12, 1)
    assert month_start(datetime(2026, 11, 30, 12, 30, tzinfo=timezone.utc), "Australia/Melbourne") == date(2026, 11, 1)
    assert local_midnight_utc(date(2026, 12, 1), "Australia/Melbourne") == datetime(2026, 11, 30, 13, 0, tzinfo=timezone.utc)
    assert next_month(date(2026, 12, 1)) == date(2027, 1, 1)


# ----- settings API ----------------------------------------------------------------


async def test_new_budget_defaults_to_warn_at_80_and_100(client, admin_headers, api_key):
    b = await make_budget(client, admin_headers)
    assert b["thresholds"] == [80, 100]
    assert b["action"] == "warn"
    assert b["period"] == "monthly"
    assert b["limit_aud"] == "15.00"
    assert b["created_by"] == "Dashboard admin (CTO)"
    assert b["status"]["spend_aud"] == "0.00" and b["status"]["over"] is False


async def test_options_list_choices_warnings_and_known_teams(client, admin_headers, api_key):
    r = await client.get("/api/budgets/options", headers=admin_headers)
    o = r.json()
    assert o["thresholds"] == [50, 60, 70, 75, 80, 90, 100]
    assert o["default_thresholds"] == [80, 100]
    actions = {a["value"]: a for a in o["actions"]}
    assert actions["warn"]["recommended"] and actions["warn"]["warning"] is None
    assert "quality" in actions["downgrade"]["warning"] and not actions["downgrade"]["recommended"]
    assert "stops working" in actions["block"]["warning"]
    assert o["teams"] == ["cx"] and o["projects"] == ["support-bot"]


async def test_budget_validation(client, admin_headers):
    bad = [
        ({"thresholds": [65]}, "Alert points must be from"),
        ({"thresholds": []}, "at least one"),
        ({"limit_aud": "0"}, "more than A$0"),
        ({"limit_aud": "lots"}, "must be a number"),
        ({"action": "explode"}, "Action must be"),
        ({"emails": ["not-an-email"]}, "valid email"),
        ({"slack_channels": ["nope"]}, "No Slack channel"),
    ]
    for fields, message in bad:
        r = await client.post("/api/budgets", json={"scope": "team", "target": "cx", "limit_aud": "10", **fields},
                              headers=admin_headers)
        assert r.status_code == 400 and message in r.json()["detail"], (fields, r.text)


async def test_one_budget_per_team_and_edit_delete(client, admin_headers):
    b = await make_budget(client, admin_headers)
    r = await client.post("/api/budgets", json={"scope": "team", "target": "cx", "limit_aud": "5"}, headers=admin_headers)
    assert r.status_code == 409
    # The same name as a project is a different budget
    await make_budget(client, admin_headers, scope="project")

    r = await client.patch(f"/api/budgets/{b['id']}", json={"thresholds": [50, 75, 90], "action": "block"}, headers=admin_headers)
    assert r.json()["thresholds"] == [50, 75, 90] and r.json()["action"] == "block"
    r = await client.delete(f"/api/budgets/{b['id']}", headers=admin_headers)
    assert r.status_code == 200
    r = await client.get("/api/budgets", headers=admin_headers)
    assert [x["scope"] for x in r.json()["budgets"]] == ["project"]


async def test_budget_endpoints_need_the_admin_login(client):
    assert (await client.get("/api/budgets")).status_code == 401
    assert (await client.post("/api/budgets", json={})).status_code == 401


async def test_spend_counts_this_month_only_in_aud(client, admin_headers, proxy_app):
    b = await make_budget(client, admin_headers)
    await spend(proxy_app, "4.00")                                   # A$6 at the fallback rate of 1.50
    await spend(proxy_app, "100", when=datetime(2020, 1, 5, tzinfo=timezone.utc))   # an old month
    await spend(proxy_app, "100", team="other")                      # another team
    r = await client.get("/api/budgets", headers=admin_headers)
    status = r.json()["budgets"][0]["status"]
    assert status["spend_aud"] == "6.00" and status["percent"] == 40.0
    assert b["id"] == r.json()["budgets"][0]["id"]


# ----- alerts ------------------------------------------------------------------


async def test_alerts_go_out_once_per_point_per_month(client, admin_headers, proxy_app, outbox):
    await make_budget(client, admin_headers, emails=["cto@example.com"], slack_channels=["eng"], teams_channels=["leads"])
    engine = proxy_app.state.budgets

    await spend(proxy_app, "7.00")         # A$10.50 of A$15 = 70%: below 80
    assert await engine.check_all() == []

    await spend(proxy_app, "1.20")         # A$12.30 = 82%
    [alert] = await engine.check_all()
    assert alert.threshold == 80
    urls = sorted(u for u, _ in outbox.sent)
    assert urls == ["https://api.resend.com/emails", "https://hooks.slack.test/eng", "https://teams.test/leads"]
    email = next(b for u, b in outbox.sent if "resend" in u)
    assert email["to"] == ["cto@example.com"] and "80%" in email["subject"]
    assert email["from"] == "Thrift AI <bot@resend.dev>"
    assert alert.deliveries == {"email:cto@example.com": "sent", "slack:eng": "sent", "teams:leads": "sent"}

    # Nothing new: nothing sent again
    outbox.sent.clear()
    assert await engine.check_all() == []
    assert outbox.sent == []

    await spend(proxy_app, "5.00")         # now over 100%
    [alert] = await engine.check_all()
    assert alert.threshold == 100
    teams = next(b for u, b in outbox.sent if "teams" in u)
    assert teams["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"

    async with proxy_app.state.db.sessionmaker() as s:
        events = (await s.execute(select(RouterEvent).where(RouterEvent.kind == "budget_alert"))).scalars().all()
    assert len(events) == 2 and "used up" in events[-1].message


async def test_a_big_jump_sends_only_the_highest_point(client, admin_headers, proxy_app, outbox):
    await make_budget(client, admin_headers, thresholds=[50, 80, 100], emails=["cto@example.com"])
    await spend(proxy_app, "20")           # straight past 100%
    [alert] = await proxy_app.state.budgets.check_all()
    assert alert.threshold == 100
    assert len(outbox.sent) == 1
    async with proxy_app.state.db.sessionmaker() as s:
        rows = (await s.execute(select(BudgetAlert))).scalars().all()
    assert sorted(r.threshold for r in rows) == [50, 80, 100]   # lower points won't fire later
    r = await client.get("/api/budget-alerts", headers=admin_headers)
    assert [a["threshold"] for a in r.json()["alerts"]] == [100]


async def test_downgrade_and_block_always_announce_100_percent(client, admin_headers, proxy_app, outbox):
    await make_budget(client, admin_headers, thresholds=[50], action="downgrade", emails=["cto@example.com"])
    await spend(proxy_app, "11")           # 110%
    [alert] = await proxy_app.state.budgets.check_all()
    assert alert.threshold == 100
    assert "Haiku" in outbox.sent[0][1]["text"]


async def test_a_failed_channel_does_not_stop_the_others(client, admin_headers, proxy_app, outbox):
    outbox.status = 404
    await make_budget(client, admin_headers, emails=["cto@example.com"], slack_channels=["eng"])
    r = await client.post("/api/budgets/1/test", headers=admin_headers)
    deliveries = r.json()["deliveries"]
    assert deliveries["slack:eng"] == "failed: webhook answered 404"
    assert deliveries["email:cto@example.com"].startswith("failed: Resend said 404")


async def test_test_alert(client, admin_headers, outbox):
    b = await make_budget(client, admin_headers, emails=["cto@example.com"])
    r = await client.post(f"/api/budgets/{b['id']}/test", headers=admin_headers)
    assert r.json()["deliveries"] == {"email:cto@example.com": "sent"}
    sent = outbox.sent[0][1]
    assert sent["subject"] == "[Thrift AI] Team cx budget: 0% used this month"
    assert "Here's where Team cx stands today. Your next alert comes at 80%." in sent["text"]


async def test_email_without_resend_key_says_how_to_set_it_up(client, admin_headers):
    b = await make_budget(client, admin_headers, emails=["cto@example.com"])
    r = await client.post(f"/api/budgets/{b['id']}/test", headers=admin_headers)
    assert "THRIFT_RESEND_API_KEY" in r.json()["deliveries"]["email"]


# ----- what happens to requests --------------------------------------------------


async def test_warn_budget_never_changes_requests(client, admin_headers, proxy_app, api_key):
    await make_budget(client, admin_headers, limit_aud="1")
    await spend(proxy_app, "50")
    r = await client.post("/v1/messages", json=_body("Write a Python function to merge two sorted lists"),
                          headers={"x-api-key": api_key})
    assert r.status_code == 200 and r.headers["x-thrift-routing"] != "budget"


async def test_downgrade_sends_everything_to_haiku_once_over(client, admin_headers, proxy_app, api_key):
    await make_budget(client, admin_headers, limit_aud="1", action="downgrade")
    coding = _body("Write a Python function to merge two sorted lists")

    r = await client.post("/v1/messages", json=coding, headers={"x-api-key": api_key})
    assert r.headers["x-thrift-model"] == "claude-opus-5-5"     # under budget: normal routing

    await spend(proxy_app, "50")
    r = await client.post("/v1/messages", json=coding, headers={"x-api-key": api_key})
    assert r.status_code == 200
    assert r.headers["x-thrift-model"] == "claude-haiku-5-5"
    assert r.headers["x-thrift-routing"] == "budget"
    assert r.json()["model"] == "claude-haiku-5-5"


async def test_block_refuses_requests_with_a_clear_error(client, admin_headers, proxy_app, api_key):
    await make_budget(client, admin_headers, scope="project", target="support-bot", limit_aud="1", action="block")
    await spend(proxy_app, "50")
    r = await client.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    assert r.status_code == 403
    assert r.json()["error"]["type"] == "permission_error"
    assert "budget" in r.json()["error"]["message"]
    assert r.headers["x-thrift-budget"] == "blocked"
    async with proxy_app.state.db.sessionmaker() as s:
        row = (await s.execute(select(RequestLog).where(RequestLog.error_type == "budget_blocked"))).scalar_one()
    assert row.status_code == 403 and (row.cost_usd or 0) == 0


async def test_strictest_budget_wins(client, admin_headers, proxy_app, api_key):
    await make_budget(client, admin_headers, limit_aud="1", action="downgrade")                         # team
    await make_budget(client, admin_headers, scope="project", target="support-bot", limit_aud="1", action="block")
    await spend(proxy_app, "50")
    r = await client.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    assert r.status_code == 403


async def test_paused_budget_does_nothing(client, admin_headers, proxy_app, api_key):
    await make_budget(client, admin_headers, limit_aud="1", action="block", enabled=False)
    await spend(proxy_app, "50")
    r = await client.post("/v1/messages", json=_body(), headers={"x-api-key": api_key})
    assert r.status_code == 200


# ----- message formats -------------------------------------------------------------


def test_named_links_parsing_ignores_bad_entries():
    assert parse_named_links("eng=https://a, ops = https://b ,bad, x=ftp://c") == {"eng": "https://a", "ops": "https://b"}


def test_alert_message_formats_escape_html():
    m = AlertMessage(title="Team <x> over", summary="s", facts=[("Spent", "A$1")], link="http://localhost:3000/budgets")
    assert "&lt;x&gt;" in m.html()
    assert m.slack_payload()["text"].startswith("Team <x> over")
    assert m.teams_payload()["attachments"][0]["content"]["actions"][0]["url"].endswith("/budgets")
