import asyncio
import time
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


async def test_check_db_reports_error_when_ping_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hanging_ping(_engine: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(health, "get_engine", lambda: object())
    monkeypatch.setattr(health, "ping", hanging_ping)
    monkeypatch.setattr(health, "PING_TIMEOUT_SECONDS", 0.05)

    assert await health.check_db() == "error"


async def test_health_answers_within_5s_when_db_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    """R25: Render's health check gives up after 5 s, so a hung DB must not hold /health."""

    async def hanging_ping(_engine: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(health, "get_engine", lambda: object())
    monkeypatch.setattr(health, "ping", hanging_ping)
    app = create_app()  # real check_db, no dependency override

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        started = time.perf_counter()
        response = await c.get("/health")
        elapsed = time.perf_counter() - started

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "error"}
    assert elapsed < 5


async def test_check_db_reports_error_when_ping_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def failing_ping(_engine: object) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr(health, "get_engine", lambda: object())
    monkeypatch.setattr(health, "ping", failing_ping)

    assert await health.check_db() == "error"
