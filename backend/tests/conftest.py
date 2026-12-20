"""Shared pytest config: event loop choice and the integration-test database gate."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine

from support.leaks import LeakCounter
from support.settings import TEST_IP_HASH_SECRET, TEST_JWT_SECRET
from support.tenants import TwoTenants, insert_two_tenants
from supportops.config import Settings, get_settings
from supportops.db.engine import build_engine, to_libpq_url
from supportops.eventloop import selector_loop

# Point the whole process (app code + Alembic env.py) at the TEST database before anything
# reads settings. Real environment variables beat .env in pydantic-settings, so this wins
# over the dev URLs in .env. An unset test URL becomes blank, never the dev one, so the tests
# that need it skip.
_from_env = Settings()
os.environ["DATABASE_URL"] = _from_env.test_database_url or ""
os.environ["APP_DATABASE_URL"] = _from_env.test_app_database_url or ""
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
def database_url() -> str:
    """Owner URL of the test database; skips the test when TEST_DATABASE_URL is not set."""
    url = get_settings().database_url
    if url is None:
        pytest.skip("TEST_DATABASE_URL not set (CI sets it; locally use the Neon test branch)")
    return url


@pytest.fixture(scope="session")
def app_database_url() -> str:
    """App-role URL of the test database: the role RLS applies to, and the only one the API uses."""
    url = get_settings().app_database_url
    if url is None:
        pytest.skip("TEST_APP_DATABASE_URL not set (supportops_app on the test database)")
    return url


@pytest.fixture(scope="session")
def superuser_database_url() -> str:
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
def migrated(database_url: str, alembic_config: Config) -> None:
    """Bring the test database to head. A sync fixture: env.py calls asyncio.run() itself.

    Once per module, not per session, because the migration tests take the schema down.
    """
    command.upgrade(alembic_config, "head")


@pytest.fixture(scope="module")
def owner_conn(database_url: str, migrated: None) -> Iterator[psycopg.Connection]:
    """Owner connection for setting up and inspecting data around a test."""
    with psycopg.connect(to_libpq_url(database_url), autocommit=True) as conn:
        yield conn


@pytest.fixture
def two_tenants(owner_conn: psycopg.Connection) -> TwoTenants:
    """Freshly inserted tenants A and B; every test starts from the same rows."""
    return insert_two_tenants(owner_conn)


@pytest.fixture
def app_conn(app_database_url: str, migrated: None) -> Iterator[psycopg.Connection]:
    """Connection as supportops_app, the role RLS applies to.

    New for each test, because a connection that has had a tenant set behaves differently.
    """
    with psycopg.connect(to_libpq_url(app_database_url), autocommit=True) as conn:
        yield conn


@pytest.fixture
async def app_engine(app_database_url: str, migrated: None) -> AsyncIterator[AsyncEngine]:
    """The API's own kind of engine, as the app role. Per test: a pool can't outlive its loop."""
    engine = build_engine(app_database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def superuser_engine(
    superuser_database_url: str, migrated: None
) -> AsyncIterator[AsyncEngine]:
    """CI only: RLS never applies here, so only the repository filters can separate tenants."""
    engine = build_engine(superuser_database_url)
    yield engine
    await engine.dispose()
