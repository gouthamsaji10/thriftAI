"""Creating, checking and revoking Thrift API keys."""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from thrift_ai.models import ApiKey

KEY_PREFIX = "thr_"


def hash_key(raw_key: str) -> str:
    # Keys are long random strings, so a plain SHA-256 is enough (no password hashing needed).
    return hashlib.sha256(raw_key.encode()).hexdigest()


async def create_key(session: AsyncSession, *, name: str, project: str, team: str) -> tuple[ApiKey, str]:
    """Create a key. Returns the stored row and the raw key, which is shown only once."""
    raw_key = KEY_PREFIX + secrets.token_urlsafe(32)
    row = ApiKey(
        name=name,
        project=project,
        team=team,
        key_prefix=raw_key[:12],
        key_hash=hash_key(raw_key),
    )
    session.add(row)
    await session.commit()
    return row, raw_key


async def find_active_key(session: AsyncSession, raw_key: str) -> ApiKey | None:
    result = await session.execute(
        select(ApiKey).where(ApiKey.key_hash == hash_key(raw_key), ApiKey.revoked_at.is_(None))
    )
    return result.scalar_one_or_none()


async def revoke_key(session: AsyncSession, key_id: int) -> bool:
    row = await session.get(ApiKey, key_id)
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.now(timezone.utc)
    await session.commit()
    return True
