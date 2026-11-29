from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from supportops.api import health
from supportops.main import create_app


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def fake_db_ok() -> health.DbStatus:
        return "ok"

    app.dependency_overrides[health.get_db_check] = lambda: fake_db_ok
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def test_health_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


async def test_check_db_reports_not_configured_without_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health, "get_engine", lambda: None)

    assert await health.check_db() == "not_configured"
