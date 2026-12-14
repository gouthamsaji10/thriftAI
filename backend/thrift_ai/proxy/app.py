"""Builds the proxy application."""

from __future__ import annotations

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from thrift_ai.config import Settings, get_settings
from thrift_ai.db import Database
from thrift_ai.fx import FxRates
from thrift_ai.proxy import admin, forward, reports
from thrift_ai.routing.router import Router, seed_builtin_task_types


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """`transport` lets tests send upstream calls straight to the mock without a network."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await seed_builtin_task_types(app.state.db)
        yield
        await app.state.http.aclose()
        await app.state.db.dispose()

    app = FastAPI(title="Thrift AI proxy", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db = Database(settings.database_url)
    app.state.http = httpx.AsyncClient(
        transport=transport,
        timeout=httpx.Timeout(
            settings.upstream_timeout_seconds, connect=settings.upstream_connect_timeout_seconds
        ),
    )
    app.state.router = Router(app.state.db, app.state.http, settings)
    app.state.fx = FxRates(app.state.http, settings)
    app.include_router(forward.router)
    app.include_router(reports.router)
    app.include_router(admin.router)

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    return app
