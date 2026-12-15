"""A pretend Slack and Teams, for trying alerts without real accounts.

Point a webhook setting at it, e.g. THRIFT_SLACK_WEBHOOKS=demo=http://mock-webhooks:8002/slack/demo,
then open http://localhost:8002 to see every message it received (newest first).
Messages are kept in memory only and vanish when it restarts.

Run: uvicorn thrift_ai.mock_webhooks.app:app --port 8002
"""

from __future__ import annotations

import html
import json
from collections import deque
from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

app = FastAPI(title="Mock Slack and Teams webhooks")
received: deque[dict] = deque(maxlen=200)


@app.post("/{service}/{name}")
async def receive(service: str, name: str, request: Request):
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "body must be JSON"}, status_code=400)
    received.appendleft({"service": service, "channel": name, "at": datetime.now(timezone.utc).isoformat(), "body": body})
    # Slack answers 200 "ok"; Teams Workflows answers 202.
    if service == "teams":
        return JSONResponse({}, status_code=202)
    return HTMLResponse("ok")


@app.get("/messages")
async def messages() -> dict:
    return {"messages": list(received)}


@app.delete("/messages")
async def clear() -> dict:
    received.clear()
    return {"cleared": True}


def _readable(item: dict) -> str:
    body = item["body"]
    if item["service"] == "slack":
        parts = [b.get("text", {}).get("text", "") for b in body.get("blocks", []) if b.get("type") == "section"]
        return "\n\n".join(parts) or body.get("text", "")
    if item["service"] == "teams":
        try:
            card = body["attachments"][0]["content"]
        except (KeyError, IndexError, TypeError):
            return json.dumps(body, indent=2)
        lines = []
        for block in card.get("body", []):
            if block.get("type") == "TextBlock":
                lines.append(block.get("text", ""))
            elif block.get("type") == "FactSet":
                lines += [f"{f.get('title')}: {f.get('value')}" for f in block.get("facts", [])]
        return "\n".join(lines)
    return json.dumps(body, indent=2)


@app.get("/", response_class=HTMLResponse)
async def page() -> str:
    cards = "".join(
        f'<div class="card"><div class="meta"><span class="tag {html.escape(m["service"])}">{html.escape(m["service"].capitalize())}</span>'
        f' #{html.escape(m["channel"])} · {html.escape(m["at"][:19].replace("T", " "))} UTC</div>'
        f'<pre>{html.escape(_readable(m))}</pre></div>'
        for m in received
    ) or '<p class="empty">No messages yet. Use "Send Alert" on the Budgets page.</p>'
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="refresh" content="5">
<title>Mock Slack and Teams</title><style>
body{{background:#170a2e;color:#f6eeff;font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 16px}}
h1{{font-size:20px}} .sub{{color:#b9a3dc;font-size:14px}}
.card{{background:#241044;border:1px solid #3d2170;border-radius:14px;padding:14px 18px;margin:14px 0}}
.meta{{color:#b9a3dc;font-size:13px}} pre{{white-space:pre-wrap;font-family:inherit;margin:10px 0 0}}
.tag{{border-radius:999px;padding:2px 8px;font-size:11px;font-weight:600}} .slack{{background:#4a154b}} .teams{{background:#464eb8}}
.empty{{color:#8a72b3}}</style></head><body>
<h1>Mock Slack and Teams</h1><p class="sub">Alerts sent to the test channels show up here. The page refreshes every 5 seconds.</p>
{cards}</body></html>"""
