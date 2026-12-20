"""Alembic environment: runs migrations over the app's async psycopg engine.

Run from the repo root:  venv/Scripts/python -m alembic -c backend/alembic.ini upgrade head
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from supportops.config import get_settings
from supportops.db.models import Base
from supportops.eventloop import selector_loop

config = context.config

if config.config_file_name is not None:
    # disable_existing_loggers=False: the default silences every logger that already exists,
    # which hides app logs (e.g. supportops.*) whenever migrations run in the same process.
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# The models' metadata, so `revision --autogenerate` and `alembic check` can compare schemas.
target_metadata = Base.metadata


def database_url() -> str:
    """Read the URL from Settings (env/.env), never alembic.ini, so secrets stay out of git."""
    url = get_settings().database_url
    if url is None:
        raise RuntimeError("DATABASE_URL is not set; see .env.example")
    return url.get_secret_value()


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of connecting (`alembic upgrade head --sql`)."""
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    # Selector loop: async psycopg fails on Windows' default Proactor loop.
    asyncio.run(run_async_migrations(), loop_factory=selector_loop)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
