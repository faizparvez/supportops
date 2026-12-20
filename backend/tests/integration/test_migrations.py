"""Migrations run up, down and up again as the owner, and create only M1's tables (AC1)."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from supportops.db.engine import to_libpq_url

pytestmark = pytest.mark.integration

M1_TABLES = {"tenants", "users", "orders", "order_items"}


def public_tables(database_url: SecretStr) -> set[str]:
    with psycopg.connect(to_libpq_url(database_url.get_secret_value())) as conn:
        rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        return {name for (name,) in rows}


# AC1 (a sync test on purpose: Alembic's env.py calls asyncio.run(), which can't nest in a loop)
def test_upgrade_downgrade_upgrade(database_url: SecretStr, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, "base")
    assert public_tables(database_url) == {"alembic_version"}

    command.upgrade(alembic_config, "head")
    assert public_tables(database_url) == M1_TABLES | {"alembic_version"}
