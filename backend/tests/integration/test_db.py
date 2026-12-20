"""Tests against a real Postgres: Neon `test` branch locally, pgvector service container in CI."""

import asyncio

import psycopg
import pytest
from pydantic import SecretStr

from support.settings import make_settings
from supportops.api import health
from supportops.db.engine import open_database, to_libpq_url

pytestmark = pytest.mark.integration


async def test_async_psycopg_runs_on_selector_loop(database_url: SecretStr) -> None:
    """Smoke test for the Windows pitfall: async psycopg must not be on a Proactor loop."""
    loop = asyncio.get_running_loop()
    assert isinstance(loop, asyncio.SelectorEventLoop)

    async with await psycopg.AsyncConnection.connect(
        to_libpq_url(database_url.get_secret_value())
    ) as conn:
        cur = await conn.execute("SELECT 1")
        assert await cur.fetchone() == (1,)


async def test_check_db_ok_as_the_app_role(app_database_url: SecretStr) -> None:
    database = open_database(make_settings(app_database_url=app_database_url))
    assert database.engine is not None
    try:
        assert await health.check_db(database) == "ok"
    finally:
        # Each test has its own loop; pooled connections can't outlive it.
        await database.engine.dispose()
