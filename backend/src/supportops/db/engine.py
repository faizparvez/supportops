"""Async SQLAlchemy engine (psycopg 3 driver)."""

import logging
from dataclasses import dataclass

from fastapi import HTTPException, Request
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from supportops.config import Settings

logger = logging.getLogger(__name__)

# 10 s: a cold Neon compute took 2.1 s to accept the first connection on the VM, too close to
# the old 3 s. /health keeps its own 4 s bound, so it may say "db": "error" while Neon wakes;
# the deploy probe retries.
CONNECT_TIMEOUT_SECONDS = 10

# libpq options for every connection. Keepalives (first probe after 60 s idle, then every 10 s,
# 3 misses) find a connection that vanished while idle in the pool; tcp_user_timeout (ms) ends a
# connection whose sent data goes unacknowledged for 10 s. Either way a silently dropped
# connection fails in about 10 s instead of hanging until the OS gives up.
CONNECT_ARGS = {
    "connect_timeout": CONNECT_TIMEOUT_SECONDS,
    "keepalives": 1,
    "keepalives_idle": 60,
    "keepalives_interval": 10,
    "keepalives_count": 3,
    "tcp_user_timeout": 10_000,
}


def to_libpq_url(sqlalchemy_url: str) -> str:
    """psycopg and LangGraph want `postgresql://`; SQLAlchemy wants `postgresql+psycopg://`."""
    url = make_url(sqlalchemy_url).set(drivername="postgresql")
    return url.render_as_string(hide_password=False)


@dataclass(frozen=True)
class Database:
    """What an app knows about its database, so "not set" and "set but unusable" stay distinct."""

    engine: AsyncEngine | None
    config_error: bool = False


def build_engine(url: str) -> AsyncEngine:
    """Create an engine with the options every connection to Neon needs. Opens no connection."""
    # pool_pre_ping: Neon suspends idle compute, so stale connections are common.
    # CONNECT_ARGS: bounded connect, and dead connections detected (see above).
    # hide_parameters: SQL errors are logged, and bound values hold emails and password hashes.
    return create_async_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        hide_parameters=True,
        connect_args=CONNECT_ARGS,
    )


def open_database(settings: Settings) -> Database:
    """Build the app's own database handle from APP_DATABASE_URL only.

    There is no fallback to DATABASE_URL: that is the owner role, which could skip row-level
    security (R9). Never raises, so a bad URL shows up in /health instead of a crash loop.
    """
    if settings.app_database_url is None:
        return Database(engine=None)
    try:
        return Database(engine=build_engine(settings.app_database_url.get_secret_value()))
    except Exception as exc:
        # Class name only: SQLAlchemy puts the URL it couldn't parse in the message.
        logger.error("APP_DATABASE_URL can't be used: %s", type(exc).__name__)
        return Database(engine=None, config_error=True)


def require_engine(request: Request) -> AsyncEngine:
    """Dependency for routes that need the database: 503 instead of a 500 when there is none."""
    database: Database = request.app.state.database
    if database.engine is None:
        raise HTTPException(status_code=503, detail="Service unavailable")
    return database.engine


async def ping(engine: AsyncEngine) -> None:
    """Run `SELECT 1`; raises if the database is unreachable. Used by the health check."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
