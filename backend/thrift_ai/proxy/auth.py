"""Request authentication: Thrift API keys for apps, an admin token for reports."""

from __future__ import annotations

import hmac

from fastapi import Request

from thrift_ai.keys import find_active_key
from thrift_ai.models import ApiKey


def _raw_key_from(request: Request) -> str | None:
    # Anthropic SDKs send x-api-key; also accept "Authorization: Bearer ..." for curl users.
    if key := request.headers.get("x-api-key"):
        return key
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return None


async def authenticate_app(request: Request) -> ApiKey | None:
    raw_key = _raw_key_from(request)
    if not raw_key:
        return None
    async with request.app.state.db.sessionmaker() as session:
        return await find_active_key(session, raw_key)


def is_admin(request: Request) -> bool:
    expected = request.app.state.settings.admin_token
    auth = request.headers.get("authorization", "")
    supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    return bool(supplied) and hmac.compare_digest(supplied, expected)
