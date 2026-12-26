"""Migrations run up, down and up again as the owner and create exactly the expected tables.

M1 AC1, spec 03 AC1 (the ingestion tables and the pgvector extension) and spec 04 AC1 (the
conversation, message, LLM-call and rate-counter tables).
"""

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from supportops.db.engine import to_libpq_url

pytestmark = pytest.mark.integration

M1_TABLES = {"tenants", "users", "orders", "order_items"}
M2_TABLES = {"documents", "chunks", "jobs"}
M3_TABLES = {"conversations", "messages", "llm_calls", "rate_counters"}


def public_tables(database_url: SecretStr) -> set[str]:
    with psycopg.connect(to_libpq_url(database_url.get_secret_value())) as conn:
        rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        # LangGraph's tables come from `python -m supportops.graph.setup`, not from Alembic, and
        # a downgrade leaves them alone (ADR-0026).
        return {name for (name,) in rows if not name.startswith("checkpoint")}


def has_vector_extension(database_url: SecretStr) -> bool:
    with psycopg.connect(to_libpq_url(database_url.get_secret_value())) as conn:
        row = conn.execute("SELECT count(*) FROM pg_extension WHERE extname = 'vector'").fetchone()
        return row is not None and row[0] == 1


# AC1 (a sync test on purpose: Alembic's env.py calls asyncio.run(), which can't nest in a loop)
def test_upgrade_downgrade_upgrade(database_url: SecretStr, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    assert public_tables(database_url) == M1_TABLES | M2_TABLES | M3_TABLES | {"alembic_version"}

    command.downgrade(alembic_config, "-1")
    assert public_tables(database_url) == M1_TABLES | M2_TABLES | {"alembic_version"}

    command.downgrade(alembic_config, "-1")
    assert public_tables(database_url) == M1_TABLES | {"alembic_version"}
    assert has_vector_extension(database_url), "downgrade leaves the extension (spec 03, R1)"

    command.downgrade(alembic_config, "base")
    assert public_tables(database_url) == {"alembic_version"}

    command.upgrade(alembic_config, "head")
    assert public_tables(database_url) == M1_TABLES | M2_TABLES | M3_TABLES | {"alembic_version"}
    assert has_vector_extension(database_url)
