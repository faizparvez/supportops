import asyncio
import time
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from support.settings import make_settings
from supportops.api import health
from supportops.db.engine import Database
from supportops.main import create_app

# The health check only passes the engine to ping(), which these tests replace.
FAKE_DATABASE = Database(engine=object())  # type: ignore[arg-type]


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


async def test_check_db_reports_not_configured_without_url() -> None:
    assert await health.check_db(Database(engine=None)) == "not_configured"


async def test_check_db_reports_error_for_an_unusable_url() -> None:
    assert await health.check_db(Database(engine=None, config_error=True)) == "error"


async def test_check_db_reports_error_when_ping_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hanging_ping(_engine: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(health, "ping", hanging_ping)
    monkeypatch.setattr(health, "PING_TIMEOUT_SECONDS", 0.05)

    assert await health.check_db(FAKE_DATABASE) == "error"


async def test_health_answers_within_5s_when_db_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    """R25: Render's health check gives up after 5 s, so a hung DB must not hold /health."""

    async def hanging_ping(_engine: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(health, "ping", hanging_ping)
    app = create_app()  # real check_db, no dependency override
    app.state.database = FAKE_DATABASE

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

    monkeypatch.setattr(health, "ping", failing_ping)

    assert await health.check_db(FAKE_DATABASE) == "error"


async def health_db(app: FastAPI) -> str:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        response = await c.get("/health")
    assert response.status_code == 200
    return str(response.json()["db"])


# AC29 (R39, closes CR4: the engine comes from the app's own settings, not a process-wide cache)
async def test_two_apps_with_different_settings_report_different_health() -> None:
    unconfigured = create_app(make_settings(app_database_url=None))
    unusable = create_app(make_settings(app_database_url="not a url"))

    assert await health_db(unconfigured) == "not_configured"
    assert await health_db(unusable) == "error"


# AC10 (R9: the owner URL alone doesn't configure the API)
async def test_health_with_only_the_owner_url_is_not_configured() -> None:
    owner_url = "postgresql+psycopg://owner:pw@db.invalid.example/appdb"

    app = create_app(make_settings(database_url=owner_url, app_database_url=None))

    assert await health_db(app) == "not_configured"
