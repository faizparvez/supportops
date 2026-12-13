"""Shared pytest config: event loop choice and the integration-test database gate."""

import asyncio
import os
from collections.abc import Callable, Mapping

import pytest

from supportops.config import Settings, get_settings
from supportops.db.engine import get_engine
from supportops.eventloop import selector_loop

# Point the whole process (app code + Alembic env.py) at the TEST database before anything
# reads settings. Real environment variables beat .env in pydantic-settings, so this wins
# over a dev DATABASE_URL in .env. No TEST_DATABASE_URL -> blank -> integration tests skip.
os.environ["DATABASE_URL"] = Settings().test_database_url or ""
get_settings.cache_clear()
get_engine.cache_clear()


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    """Run every async test on a selector loop, matching uvicorn and Alembic (psycopg needs it)."""
    return {"selector": selector_loop}


@pytest.fixture
def database_url() -> str:
    """SQLAlchemy URL of the test database; skips the test when DATABASE_URL is not set."""
    url = get_settings().database_url
    if url is None:
        pytest.skip("TEST_DATABASE_URL not set (CI sets it; locally use the Neon test branch)")
    return url
