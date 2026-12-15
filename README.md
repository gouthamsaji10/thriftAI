# Thrift AI

Thrift AI sits between your company's apps and the Anthropic API. Apps send their
Claude requests to Thrift AI instead of straight to Anthropic. Thrift AI works out what
kind of task each request is, sends it to the best-value Claude model for that task,
passes the answer back, and records what it cost, what it would have cost, and who it
was for.

**Where we are: all 4 planned steps are built. Next: testing with a real Anthropic key.**

| Step | What | Status |
|---|---|---|
| 1 | Proxy, mock Anthropic API, usage and cost logging | ✅ Done |
| 2 | Task detection and automatic routing to the best-value model | ✅ Done |
| 3 | CTO dashboard and live routing feed | ✅ Done |
| 4 | Budgets and alerts | ✅ Done |

## What step 1 does

- **Proxy** (`localhost:8000`): a drop-in replacement for `https://api.anthropic.com`.
  Normal and streamed answers both work, and the official Anthropic SDKs work unchanged.
- **Thrift keys**: each app gets its own `thr_...` key, tied to a project and a team.
  The company's real Anthropic key stays inside Thrift AI, so apps never see it.
- **Usage log**: every request is saved with its tokens (including prompt-cache reads
  and writes), cost in USD, model, project, team, user, feature, speed and any error.
- **Costs**: worked out from Anthropic's current price list in
  `backend/thrift_ai/pricing.py`, including cache pricing, Haiku 5.5's long-prompt
  pricing, fast mode, US-only inference and web search fees.
- **Mock Anthropic** (`localhost:8001`): a fake Anthropic API so you can build and test
  without spending anything.
- **Reports**: `GET /api/usage/summary` and `GET /api/requests`. The dashboard is built on these.

## The dashboard (step 3)

Open http://localhost:3000 and log in with your `THRIFT_ADMIN_TOKEN` (or
`THRIFT_DASHBOARD_PASSWORD` if you set one). Money is shown in AUD with USD in brackets,
using the European Central Bank's daily rate (a fixed A$1.50 per US$1 if it can't be fetched).

- **Overview**: spend, money saved by routing, requests, the router's own cost, a daily
  chart of actual spend against spend without Thrift AI, spend by model and task type,
  and recent highlights. Pick 7, 30 or 90 days.
- **Breakdown**: spend by project, team, user, feature, model, task type or API key,
  as bars and a full table.
- **Live feed**: every request as it happens, with the task found, the model picked, the
  model the app asked for, tokens and cost. Errors, retries on a bigger model, tag
  mismatches, locked models and costly requests are highlighted. Router updates (new task
  types, lock and key changes) show alongside. Pause it to read without it moving.
- **Routing**: change which model each task type goes to, rename task types (new ones the
  router found are marked), and lock a project to one model. Before a lock takes effect
  you see the warning and what the last 30 days would have cost on that model.
- **API keys**: create a key for a project and team (the full key is shown once, with a
  copy button) and revoke keys.

The dashboard's own settings are in [dashboard/README.md](dashboard/README.md).

## Budgets and alerts (step 4)

Open **Budgets & alerts** in the dashboard.

- **A budget** is a monthly limit in AUD for one team or one project (names as on the API
  keys). Months start at midnight on the 1st, Melbourne time (`THRIFT_BUDGET_TIMEZONE`).
  Spend counts everything the team or project spent this month, including the router's
  own Haiku checks, converted from USD at today's rate.
- **Alert points**: pick any of 50, 60, 70, 75, 80, 90 and 100% (80% and 100% by default).
  Each point alerts once a month. If spend jumps past several points at once, only the
  highest is sent.
- **When the limit is used up**:
  - *Warn only* (default, recommended): alerts are sent and nothing else changes.
  - *Switch to cheaper models* (not recommended): every request goes to Haiku until the month
    ends. Answer quality drops for hard work, retries on a bigger model are off, and it
    overrides project locks. Requests only a bigger model can handle stay on their model.
  - *Block requests* (not recommended): requests are refused with a `403 permission_error`
    until the month ends or the limit is raised. Every app on that budget stops working.
  - The dashboard shows these warnings and asks you to confirm before saving either one.
  - When a team budget and a project budget both apply, the strictest one wins.
  - Spend is re-checked every few seconds, so a few requests can get through just as a
    limit is reached.
- **Who hears about it**: each budget has its own email addresses, Slack channels and
  Teams channels. **Send Alert** sends a status update to all of them, which also checks they work. Alerts also appear in the live
  feed, and under **Alerts sent** with a result for each channel.
- **Secrets stay in `.env`**: the Resend API key and the Slack/Teams webhook links are
  never stored in the database or shown in the dashboard. The dashboard only sees the
  channel names. See `.env.example`.
- **Trying it without real accounts**: Docker Compose runs a test inbox (Mailpit,
  http://localhost:8025) that gets a copy of every email, and a pretend Slack/Teams
  (http://localhost:8002) behind the `demo-slack` and `demo-teams` channels.
- **Roles**: there is one shared login today, and it acts as the CTO. Every budget records
  who changed it, and all permission checks go through `backend/thrift_ai/access.py`,
  which already describes CTO, manager (own teams only) and employee (view only) roles for
  when separate logins are added.

API: `GET/POST /api/budgets`, `PATCH/DELETE /api/budgets/{id}`,
`POST /api/budgets/{id}/test`, `GET /api/budgets/options`, `GET /api/budget-alerts`.

## How routing works (step 2)

Every request is sorted into a **task type**, and each task type has a model:

| Model | Task types |
|---|---|
| Opus | coding, multi-step reasoning and maths, complex analysis |
| Sonnet | summarising documents, writing and editing, general chat |
| Haiku | web research and tool use, data extraction, classification, translation, short Q&A |

The company can change any of these (see "Change routing settings" below).

How a request is sorted:

1. **Rules** read the request (well under a millisecond). If they're sure, that's the answer.
2. **Feature tag double check.** If the app sends an `x-thrift-feature` tag (like
   `ticket-summary`), it's compared with what the rules found. If they agree, done.
3. **Haiku check.** If the rules aren't sure, or the tag and the rules disagree, Claude Haiku
   decides (adds roughly a third of a second, costs a tiny fraction of a cent, logged as
   router overhead).
4. **New kinds of task.** If Haiku says a request fits none of the task types, it names a
   new one (like "Workflow design") and rates it easy, medium or hard, which picks Haiku,
   Sonnet or Opus. The new type goes live immediately, is recognised by keywords next time,
   and shows up in the event feed for the CTO.
5. If Haiku can't be reached, the router uses its best guess, or Sonnet if it has none.

Other rules:

- **Project lock.** A project can be locked to one model, which turns routing off for it.
  This isn't recommended: you get a warning and an estimate of what it would have cost.
- **Conversations stay on their model.** Follow-up messages stay on the same model, so
  answers stay consistent and prompt caching keeps working. A conversation moves up to a
  stronger model if a later message is clearly harder, and never moves down.
- **Automatic retry.** If a cheaper model declines, returns broken JSON when JSON was
  required, or is overloaded, the request is retried once on the next model up (normal
  requests only; streamed answers can't be retried after they've started). Both attempts
  are logged.
- **Safe switching.** Some request settings only work on some models. Thrift AI adjusts the
  ones it safely can (for example removing `temperature`), and keeps the app's own model
  when switching would change what the app asked for (for example a forced tool call).

Every response says what happened, in these headers:

| Header | Example |
|---|---|
| `x-thrift-model` | `claude-haiku-5-5` |
| `x-thrift-task-type` | `translation` |
| `x-thrift-routing` | `rules`, `rules+tag`, `tag`, `haiku`, `haiku-new`, `conversation`, `conversation-upgrade`, `escalated`, `lock`, `fallback` |
| `x-thrift-routing-reason` | `Translation (detected from the request) -> Haiku` |

## Run it (with Docker Desktop)

```bash
cd "Thrift AI"
cp .env.example .env          # then open .env and change THRIFT_ADMIN_TOKEN
docker compose up --build
```

Then open http://localhost:3000 for the dashboard (http://localhost:8025 is the test
inbox for email alerts, and http://localhost:8002 the pretend Slack/Teams). To create a key for an app, use the
dashboard's **API keys** page, or in a second terminal:

```bash
docker compose exec proxy python -m thrift_ai.cli create-key \
  --name "Support bot" --project support-bot --team customer-success
```

Copy the `thr_...` key it prints. It is only shown once.

## Run it (without Docker)

You need Python 3.12 or newer. This uses a local SQLite file instead of Postgres.

```bash
cd "Thrift AI/backend"
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head

# Terminal 1: the mock Anthropic API
uvicorn thrift_ai.mock_anthropic.app:app --port 8001
# Terminal 2: the proxy
uvicorn thrift_ai.proxy.main:app --port 8000
# Terminal 3: create a key
python -m thrift_ai.cli create-key --name "Support bot" --project support-bot --team customer-success
```

## Send a request through it

With curl:

```bash
curl http://localhost:8000/v1/messages \
  -H "x-api-key: thr_YOUR_KEY" \
  -H "content-type: application/json" \
  -H "x-thrift-user: goutham" \
  -H "x-thrift-feature: ticket-summary" \
  -d '{"model": "claude-haiku-5-5", "max_tokens": 200,
       "messages": [{"role": "user", "content": "Hello!"}]}'
```

With the Anthropic Python SDK, change only the key and `base_url`:

```python
import anthropic

client = anthropic.Anthropic(
    api_key="thr_YOUR_KEY",
    base_url="http://localhost:8000",
    default_headers={"x-thrift-user": "goutham", "x-thrift-feature": "ticket-summary"},
)
reply = client.messages.create(
    model="claude-haiku-5-5", max_tokens=200,
    messages=[{"role": "user", "content": "Hello!"}],
)
```

`x-thrift-user` and `x-thrift-feature` are optional labels. Project and team always come
from the key. Every response has an `x-thrift-request-id` header that matches its log row.

### Testing tricks (mock only)

Put one of these in your message:

- `[mock:error:429]`, `[mock:error:500]`, `[mock:error:529]` simulate an Anthropic error;
  add a model to fail only on that model, like `[mock:error:529:claude-haiku-5-5]`
- `[mock:refuse:claude-haiku-5-5]` makes that model decline (to see the automatic retry)
- `[mock:cache]` pretends most of the prompt was a cache hit
- `[mock:judge:coding:hard]` makes the mock's Haiku check answer "coding"
- `[mock:judge:new:Diagram creation:medium]` makes it report a brand-new task type
- `[mock:judge:fail]` makes the Haiku check fail

The Haiku check only runs when the rules are unsure, so put the judge markers in a vague
message, like `Hmm, can you help? [mock:judge:new:Diagram creation:medium]`.

## See the spend

The dashboard shows all of this. The same numbers are available from the API:

```bash
curl -H "authorization: Bearer YOUR_ADMIN_TOKEN" \
  "http://localhost:8000/api/usage/summary?group_by=project"
```

`group_by` can be `project`, `team`, `user`, `feature`, `model`, `api_key` or `task_type`.
Add `since=2026-12-01T00:00:00Z` and/or `until=...` to pick a date range.
Each group shows `cost_usd` (what was spent, Haiku checks included), `baseline_cost_usd`
(what the apps' own model choices would have cost) and `savings_usd`.
`/api/requests?limit=50` lists the latest requests with their routing decisions, and
`/api/events` lists new task types, lock changes and retries. `/api/usage/timeseries`
gives spend per hour or day, `/api/live` streams new requests and events (server-sent
events), `/api/keys` manages keys and `/api/fx` gives the USD to AUD rate.

## Change routing settings

With the command line (put `docker compose exec proxy` in front when using Docker):

```bash
python -m thrift_ai.cli list-task-types
python -m thrift_ai.cli set-task-model translation claude-sonnet-5-5
python -m thrift_ai.cli lock-project support-bot claude-opus-5-5     # not recommended
python -m thrift_ai.cli unlock-project support-bot
```

Or with the admin API (`authorization: Bearer YOUR_ADMIN_TOKEN`):
`GET /api/task-types`, `PATCH /api/task-types/{slug}` with `{"model": "...", "name": "..."}`,
`GET` / `PUT /api/projects/{project}/lock` with `{"enabled": true, "model": "claude-opus-5-5"}`.

Set `THRIFT_ROUTING_ENABLED=false` in `.env` to turn routing off everywhere.

## Check how well routing works

```bash
python -m thrift_ai.evals.route_eval           # rules only: free
python -m thrift_ai.evals.route_eval --judge   # also asks Haiku (real API: tiny cost)
```

It runs `backend/evals/routing_testset.jsonl` (74 realistic requests) and reports how often
the rules are sure, how often they're right, and the estimated saving compared with
sending everything to Opus.

## Switch to the real Anthropic API

1. Sign up at the Claude Console (platform.claude.com), buy credits (minimum $5), and create an API key.
   Set a monthly spend limit in the Console as a safety net.
2. In `.env`, uncomment `THRIFT_ANTHROPIC_BASE_URL=https://api.anthropic.com` and
   `THRIFT_ANTHROPIC_API_KEY=` with your key.
3. Restart: `docker compose up --build`.

## Manage keys

```bash
python -m thrift_ai.cli list-keys
python -m thrift_ai.cli revoke-key 3
```

(Put `docker compose exec proxy` in front when running with Docker.)

## Run the tests

```bash
cd backend && source .venv/bin/activate
pytest
```

For the dashboard: `cd dashboard && npm run lint && npm run build`.

## Project layout

```
docker-compose.yml          Postgres + mock + proxy + dashboard + test inbox + pretend Slack/Teams
.env.example                settings template
backend/
  thrift_ai/
    proxy/forward.py        routes each request, passes it to Anthropic, streams answers back
    proxy/reports.py        spend summary, requests, spend over time, live feed
    proxy/admin.py          task types, project locks, event feed, keys, exchange rate
    proxy/budgets_api.py    budget settings, test alerts, alert history
    budgets/rules.py        alert points, actions and their warnings, budget months
    budgets/engine.py       spend per budget, switch-to-Haiku/block, sending alerts once
    budgets/notify.py       email (Resend + test inbox), Slack and Teams messages
    access.py               who is making a change (CTO today; managers/employees later)
    mock_webhooks/app.py    the pretend Slack and Teams
    routing/catalog.py      the three models and the built-in task types
    routing/detector.py     fast rules and feature-tag matching
    routing/judge.py        the Haiku check
    routing/router.py       puts the decision together
    routing/compat.py       makes a request valid for the chosen model
    evals/route_eval.py     routing accuracy report
    proxy/auth.py           Thrift keys and admin token
    proxy/recorder.py       writes one usage-log row per request
    pricing.py              Anthropic price table and cost maths
    usage.py                reads token usage from normal and streamed answers
    keys.py, cli.py         creating and revoking keys
    mock_anthropic/app.py   the fake Anthropic API
    models.py, db.py        database tables and connection
  migrations/               database schema changes (Alembic)
  evals/                    the routing test set
  tests/                    automated tests
dashboard/                  the CTO dashboard (Next.js)
  src/app/(app)/            the pages: overview, breakdown, live, routing, budgets, keys
  src/app/login/            the login page
  src/app/api/              login, logout, and the pass-through to the proxy's /api
  src/components/           charts, money display (AUD + USD), layout
  src/proxy.ts              sends anyone not logged in to the login page
```
