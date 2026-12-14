# Thrift AI dashboard

The CTO dashboard: spend overview, breakdowns, the live feed, routing settings and API keys.
Costs are shown in AUD with USD in brackets.

It talks to the proxy's `/api` endpoints through its own server, which adds the admin token,
so the token never reaches the browser.

## Run it

With Docker, `docker compose up --build` from the project folder starts it on
http://localhost:3000 along with everything else.

Without Docker (needs Node 20.9 or newer, and the proxy running on port 8000):

```bash
cd dashboard
npm install
THRIFT_ADMIN_TOKEN=change-me THRIFT_API_URL=http://localhost:8000 npm run dev
```

## Settings

| Variable | What it does |
|---|---|
| `THRIFT_ADMIN_TOKEN` | Must match the proxy's. Also the login password unless `THRIFT_DASHBOARD_PASSWORD` is set. |
| `THRIFT_DASHBOARD_PASSWORD` | Optional separate login password. |
| `THRIFT_SESSION_SECRET` | Optional key for signing the login cookie (defaults to the admin token). |
| `THRIFT_API_URL` | Where the proxy is. Default `http://localhost:8000`. |
| `THRIFT_INSECURE_COOKIES` | `true` lets the login cookie work over plain http (needed for localhost in production mode). |

Logins last 12 hours.
