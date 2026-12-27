"""Migrations run up, down and up again as the owner and create exactly the expected tables.

M1 AC1, spec 03 AC1 (the ingestion tables and the pgvector extension) and spec 04 AC1 (the
conversation, message, LLM-call and rate-counter tables). Spec 06 adds 0005 (tickets and
tool_calls, AC31) and the rows that must survive its downgrade (AC9). 0006 adds refunds and
approvals (AC31).
"""

from datetime import UTC, datetime
from uuid import uuid4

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
M4_TABLES = {"tickets", "tool_calls"}
M5_TABLES = {"refunds", "approvals"}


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


# AC1, AC31 (a sync test on purpose: Alembic's env.py calls asyncio.run(), which can't nest)
def test_upgrade_downgrade_upgrade(database_url: SecretStr, alembic_config: Config) -> None:
    command.upgrade(alembic_config, "head")
    everything = M1_TABLES | M2_TABLES | M3_TABLES | M4_TABLES | M5_TABLES | {"alembic_version"}
    assert public_tables(database_url) == everything

    command.downgrade(alembic_config, "-1")
    # AC31: 0006 creates only refunds and approvals, and its downgrade removes only them.
    assert public_tables(database_url) == (
        M1_TABLES | M2_TABLES | M3_TABLES | M4_TABLES | {"alembic_version"}
    )

    command.downgrade(alembic_config, "-1")
    # AC31: 0005 creates only tickets and tool_calls, and its downgrade removes only them.
    assert public_tables(database_url) == M1_TABLES | M2_TABLES | M3_TABLES | {"alembic_version"}

    command.downgrade(alembic_config, "-1")
    assert public_tables(database_url) == M1_TABLES | M2_TABLES | {"alembic_version"}

    command.downgrade(alembic_config, "-1")
    assert public_tables(database_url) == M1_TABLES | {"alembic_version"}
    assert has_vector_extension(database_url), "downgrade leaves the extension (spec 03, R1)"

    command.downgrade(alembic_config, "base")
    assert public_tables(database_url) == {"alembic_version"}

    command.upgrade(alembic_config, "head")
    assert public_tables(database_url) == everything
    assert has_vector_extension(database_url)


# AC9 (the migration part): rows written with the widened checks outlive a downgrade to 0004,
# because the narrow checks come back as NOT VALID, and then upgrade cleanly again.
def test_rows_with_new_roles_and_scopes_survive_downgrade_0005(
    database_url: SecretStr, alembic_config: Config
) -> None:
    command.upgrade(alembic_config, "head")
    tenant_id = uuid4()
    roles = ("classifier", "order_agent", "collect_details")
    url = to_libpq_url(database_url.get_secret_value())
    with psycopg.connect(url) as conn:
        conn.execute("TRUNCATE tenants, rate_counters CASCADE")
        conn.execute(
            "INSERT INTO tenants (id, name, slug) VALUES (%s, 'Survivor', 'survivor')", (tenant_id,)
        )
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        for role in roles:
            conn.execute(
                "INSERT INTO llm_calls (id, tenant_id, role, provider, model, prompt_tokens,"
                " completion_tokens, usage_reported, status)"
                " VALUES (%s, %s, %s, 'groq', 'openai/gpt-oss-20b', 10, 5, true, 'ok')",
                (uuid4(), tenant_id, role),
            )
        conn.execute(
            "INSERT INTO rate_counters (scope, key, window_start, count)"
            " VALUES ('conversation_poll_ip_minute', 'k', %s, 1)",
            (datetime.now(UTC).replace(second=0, microsecond=0),),
        )
        conn.commit()

    command.downgrade(alembic_config, "0004")
    command.upgrade(alembic_config, "head")

    with psycopg.connect(url) as conn:
        conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))
        found = {r[0] for r in conn.execute("SELECT role FROM llm_calls")}
        counters = conn.execute("SELECT count(*) FROM rate_counters").fetchone()
        conn.execute("TRUNCATE tenants, rate_counters CASCADE")
        conn.commit()
    assert found == set(roles)
    assert counters is not None and counters[0] == 1
