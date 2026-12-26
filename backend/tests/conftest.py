"""Shared pytest config: event loop choice and the integration-test database gate."""

import asyncio
import os
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.graph import graph_runner  # noqa: F401 - a fixture, shared by every test module
from support.leaks import LeakCounter
from support.settings import TEST_IP_HASH_SECRET, TEST_JWT_SECRET, make_settings
from support.tenants import TwoTenants, add_job_bait, empty_database, insert_two_tenants
from supportops.config import Settings, get_settings
from supportops.db.engine import build_engine, to_libpq_url
from supportops.eventloop import selector_loop
from supportops.graph.runner import setup_checkpoints
from supportops.seed.seeder import seed

# Point the whole process (app code + Alembic env.py) at the TEST database before anything
# reads settings. Real environment variables beat .env in pydantic-settings, so this wins
# over the dev URLs in .env. An unset test URL becomes blank, never the dev one, so the tests
# that need it skip.
_from_env = Settings()
for _name, _url in (
    ("DATABASE_URL", _from_env.test_database_url),
    ("APP_DATABASE_URL", _from_env.test_app_database_url),
    ("CHECKPOINT_DATABASE_URL", _from_env.test_app_database_url),
):
    os.environ[_name] = _url.get_secret_value() if _url else ""
os.environ["JWT_SECRET"] = TEST_JWT_SECRET
os.environ["IP_HASH_SECRET"] = TEST_IP_HASH_SECRET
get_settings.cache_clear()


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    """Run every async test on a selector loop, matching uvicorn and Alembic (psycopg needs it)."""
    return {"selector": selector_loop}


LEAK_COUNTER = LeakCounter()


def pytest_sessionfinish() -> None:
    """Write the leak totals for scripts/check_leaks.py (CI sets LEAK_REPORT)."""
    report = os.environ.get("LEAK_REPORT")
    if report:
        LEAK_COUNTER.write(Path(report))


@pytest.fixture
def leak_counter() -> LeakCounter:
    """The run's one counter: every isolation test records its probes here."""
    return LEAK_COUNTER


@pytest.fixture(scope="session")
def database_url() -> SecretStr:
    """Owner URL of the test database; skips the test when TEST_DATABASE_URL is not set.

    The URL fixtures return SecretStr because pytest prints a failing test's arguments.
    """
    url = get_settings().database_url
    if url is None:
        pytest.skip("TEST_DATABASE_URL not set (CI sets it; locally use the Neon test branch)")
    return url


@pytest.fixture(scope="session")
def app_database_url() -> SecretStr:
    """App-role URL of the test database: the role RLS applies to, and the only one the API uses."""
    url = get_settings().app_database_url
    if url is None:
        pytest.skip("TEST_APP_DATABASE_URL not set (supportops_app on the test database)")
    return url


@pytest.fixture(scope="session")
def superuser_database_url() -> SecretStr:
    """Superuser URL, CI only: Neon gives no superuser, so these tests skip locally."""
    url = get_settings().test_superuser_database_url
    if url is None:
        pytest.skip("CI only: TEST_SUPERUSER_DATABASE_URL not set")
    return url


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    """The project's Alembic config; env.py reads the owner URL from the settings above."""
    return Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))


@pytest.fixture(scope="module")
def migrated(database_url: SecretStr, alembic_config: Config) -> None:
    """Bring the test database to head. A sync fixture: env.py calls asyncio.run() itself.

    Once per module, not per session, because the migration tests take the schema down.
    """
    command.upgrade(alembic_config, "head")
    # LangGraph's tables are created by its own setup(), not by Alembic (ADR-0026).
    asyncio.run(setup_checkpoints(database_url.get_secret_value()), loop_factory=selector_loop)


@pytest.fixture(scope="module")
def owner_conn(database_url: SecretStr, migrated: None) -> Iterator[psycopg.Connection]:
    """Owner connection for setting up and inspecting data around a test."""
    with psycopg.connect(to_libpq_url(database_url.get_secret_value()), autocommit=True) as conn:
        yield conn


@pytest.fixture
def two_tenants(owner_conn: psycopg.Connection) -> TwoTenants:
    """Freshly inserted tenants A and B; every test starts from the same rows."""
    return insert_two_tenants(owner_conn)


@pytest.fixture
def two_tenants_with_job_bait(
    owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> TwoTenants:
    """Tenants A and B plus a claimable queued job and an expired lease in each.

    Isolation tests only: a worker's drain claims jobs in every tenant, so worker tests use
    `two_tenants`, which has nothing to claim.
    """
    return add_job_bait(owner_conn, two_tenants)


@pytest.fixture
def app_conn(app_database_url: SecretStr, migrated: None) -> Iterator[psycopg.Connection]:
    """Connection as supportops_app, the role RLS applies to.

    New for each test, because a connection that has had a tenant set behaves differently.
    """
    with psycopg.connect(
        to_libpq_url(app_database_url.get_secret_value()), autocommit=True
    ) as conn:
        yield conn


@pytest.fixture
async def app_engine(app_database_url: SecretStr, migrated: None) -> AsyncIterator[AsyncEngine]:
    """The API's own kind of engine, as the app role. Per test: a pool can't outlive its loop."""
    engine = build_engine(app_database_url.get_secret_value())
    yield engine
    await engine.dispose()


@pytest.fixture
async def superuser_engine(
    superuser_database_url: SecretStr, migrated: None
) -> AsyncIterator[AsyncEngine]:
    """CI only: RLS never applies here, so only the repository filters can separate tenants."""
    engine = build_engine(superuser_database_url.get_secret_value())
    yield engine
    await engine.dispose()


@pytest.fixture
def api_settings(app_database_url: SecretStr, migrated: None) -> Settings:
    """Settings for an app that uses the test database as the app role, like production."""
    return make_settings(app_database_url=app_database_url)


@pytest.fixture
async def api_app(api_settings: Settings) -> AsyncIterator[FastAPI]:
    """The real app. httpx doesn't run the lifespan, so its engine is disposed here."""
    # Imported here: supportops.main builds its own app from the environment on import, which
    # must happen after the lines at the top of this file have switched it to the test database.
    from supportops.main import create_app

    app = create_app(api_settings)
    yield app
    await app.state.database.engine.dispose()


SeedDatabase = Callable[..., Awaitable[None]]


@pytest.fixture
def seed_database(database_url: SecretStr, owner_conn: psycopg.Connection) -> SeedDatabase:
    """Empty the database and run the real seeder, optionally with a clock in the past."""

    async def run(now: datetime | None = None) -> None:
        empty_database(owner_conn)
        engine = build_engine(database_url.get_secret_value())
        try:
            await seed(engine, admin_password="x" * 20, now=now or datetime.now(UTC))
        finally:
            await engine.dispose()

    return run
