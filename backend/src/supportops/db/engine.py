"""Async SQLAlchemy engine (psycopg 3 driver)."""

from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from supportops.config import get_settings

CONNECT_TIMEOUT_SECONDS = 5


@lru_cache
def get_engine() -> AsyncEngine | None:
    """Create the process-wide engine lazily, or None when no DATABASE_URL is configured."""
    url = get_settings().database_url
    if url is None:
        return None
    # pool_pre_ping: Neon suspends idle compute, so stale connections are common.
    # connect_timeout (libpq, seconds): fail fast instead of hanging on an unreachable host.
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": CONNECT_TIMEOUT_SECONDS},
    )


async def ping(engine: AsyncEngine) -> None:
    """Run `SELECT 1`; raises if the database is unreachable. Used by the health check."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
