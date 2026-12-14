import httpx
import pytest

from thrift_ai.config import Settings
from thrift_ai.keys import create_key
from thrift_ai.mock_anthropic.app import app as mock_app
from thrift_ai.models import Base
from thrift_ai.proxy.app import create_app
from thrift_ai.routing.router import seed_builtin_task_types

ADMIN_TOKEN = "test-admin-token"


@pytest.fixture
async def proxy_app(tmp_path):
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        anthropic_base_url="http://mock-anthropic",
        anthropic_api_key="real-company-key",
        admin_token=ADMIN_TOKEN,
    )
    # Upstream calls go straight into the mock app, no network involved.
    app = create_app(settings, transport=httpx.ASGITransport(app=mock_app))
    async with app.state.db.engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await seed_builtin_task_types(app.state.db)
    yield app
    await app.state.http.aclose()
    await app.state.db.dispose()


@pytest.fixture
async def client(proxy_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=proxy_app), base_url="http://thrift"
    ) as c:
        yield c


@pytest.fixture
async def api_key(proxy_app) -> str:
    async with proxy_app.state.db.sessionmaker() as session:
        _, raw_key = await create_key(session, name="Test app", project="support-bot", team="cx")
    return raw_key


@pytest.fixture
def admin_headers() -> dict[str, str]:
    return {"authorization": f"Bearer {ADMIN_TOKEN}"}
