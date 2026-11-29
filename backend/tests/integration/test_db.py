"""Tests against a real Postgres: Neon `test` branch locally, pgvector service container in CI."""

import asyncio
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url

from supportops.api import health
from supportops.db.engine import get_engine

pytestmark = pytest.mark.integration

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def libpq_url(sqlalchemy_url: str) -> str:
    """psycopg wants `postgresql://`, SQLAlchemy wants `postgresql+psycopg://`."""
    url = make_url(sqlalchemy_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


async def test_async_psycopg_runs_on_selector_loop(database_url: str) -> None:
    """Smoke test for the Windows pitfall: async psycopg must not be on a Proactor loop."""
    loop = asyncio.get_running_loop()
    assert isinstance(loop, asyncio.SelectorEventLoop)

    async with await psycopg.AsyncConnection.connect(libpq_url(database_url)) as conn:
        cur = await conn.execute("SELECT 1")
        assert await cur.fetchone() == (1,)


async def test_check_db_ok_against_real_database(database_url: str) -> None:
    try:
        assert await health.check_db() == "ok"
    finally:
        # Each test has its own loop; pooled connections can't outlive it.
        engine = get_engine()
        if engine is not None:
            await engine.dispose()


def test_migrations_upgrade_and_downgrade(database_url: str) -> None:
    """Sync test on purpose: Alembic's env.py calls asyncio.run(), which can't nest in a loop."""
    cfg = Config(str(ALEMBIC_INI))
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
