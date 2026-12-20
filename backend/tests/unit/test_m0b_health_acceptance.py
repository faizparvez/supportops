"""Acceptance tests for spec 01, R25 / AC21: /health always answers 200 within Render's 5 s.

The full-length hang (real 4 s bound, real clock) is
`test_health.py::test_health_answers_within_5s_when_db_hangs`; these tests cover the other
failure shapes quickly and pin the bounds the spec fixes.

AC21: test_health_timeout_bounds_fit_render_check,
      test_health_db_failure_returns_200_with_db_error,
      test_health_db_hang_with_short_bound_returns_200_with_db_error,
      test_health_without_database_returns_200_not_configured
"""

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from supportops.api import health
from supportops.db import engine
from supportops.db.engine import Database
from supportops.main import create_app

DSN_FRAGMENT = "hunter2pw@db.invalid.example"
RENDER_HEALTH_TIMEOUT_SECONDS = 5


# ping() is replaced in these tests, so the engine is never used.
FAKE_DATABASE = Database(engine=object())  # type: ignore[arg-type]


async def get_health(database: Database = FAKE_DATABASE) -> tuple[int, dict[str, str], str]:
    app = create_app()  # real check_db, no dependency override
    app.state.database = database
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    return response.status_code, response.json(), response.text


# AC21 (R25: 3 s connect, 4 s overall, under Render's 5 s)
def test_health_timeout_bounds_fit_render_check() -> None:
    assert engine.CONNECT_TIMEOUT_SECONDS == 3
    assert health.PING_TIMEOUT_SECONDS == 4
    assert engine.CONNECT_TIMEOUT_SECONDS < health.PING_TIMEOUT_SECONDS
    assert health.PING_TIMEOUT_SECONDS < RENDER_HEALTH_TIMEOUT_SECONDS


# AC21 (R25: a DB failure never becomes a 5xx, and no details leak)
@pytest.mark.parametrize(
    "error",
    [
        OSError(f"connection refused: postgresql://u:{DSN_FRAGMENT}/x"),
        TimeoutError("connect timed out"),
        RuntimeError(f"server closed the connection: {DSN_FRAGMENT}"),
    ],
    ids=["os-error", "timeout", "runtime-error"],
)
async def test_health_db_failure_returns_200_with_db_error(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def failing_ping(_engine: object) -> None:
        raise error

    monkeypatch.setattr(health, "ping", failing_ping)

    status, body, text = await get_health()

    assert status == 200
    assert body == {"status": "ok", "db": "error"}
    assert DSN_FRAGMENT not in text


# AC21 (the bound is what stops a hung ping; shortened so the test stays fast)
async def test_health_db_hang_with_short_bound_returns_200_with_db_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def hanging_ping(_engine: object) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(health, "ping", hanging_ping)
    monkeypatch.setattr(health, "PING_TIMEOUT_SECONDS", 0.05)

    status, body, _ = await get_health()

    assert status == 200
    assert body["db"] != "ok"


# AC21 (health contract: no database configured is still 200)
async def test_health_without_database_returns_200_not_configured() -> None:
    status, body, _ = await get_health(Database(engine=None))

    assert status == 200
    assert body == {"status": "ok", "db": "not_configured"}
