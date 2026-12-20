"""Every table with a tenant_id has forced RLS and a read-and-write policy (AC2, R3, R6).

The list comes from the catalog, so a later migration that adds a tenant table without RLS
fails here without anyone remembering to update this test.
"""

import psycopg
import pytest

pytestmark = pytest.mark.integration


def tenant_tables(conn: psycopg.Connection) -> dict[str, tuple[bool, bool, bool]]:
    """{table: (RLS enabled, RLS forced, tenant_id NOT NULL)}; fails if it finds too few."""
    rows = conn.execute(
        "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, a.attnotnull"
        " FROM pg_class c"
        " JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = 'public'"
        " JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'tenant_id'"
        " WHERE c.relkind IN ('r', 'p') AND NOT a.attisdropped"
    )
    tables = {name: (enabled, forced, not_null) for name, enabled, forced, not_null in rows}
    assert set(tables) >= {"users", "orders", "order_items"}, "the query found too few tables"
    return tables


# AC2
def test_every_tenant_table_has_rls_enabled_and_forced(owner_conn: psycopg.Connection) -> None:
    tables = tenant_tables(owner_conn)

    assert {name: flags for name, flags in tables.items() if flags != (True, True, True)} == {}


# AC2 (R6: one policy for reads and writes; RLS without a policy would refuse everything)
def test_every_tenant_table_has_a_policy_for_reads_and_writes(
    owner_conn: psycopg.Connection,
) -> None:
    rows = owner_conn.execute(
        "SELECT tablename FROM pg_policies WHERE schemaname = 'public' AND cmd = 'ALL'"
        " AND permissive = 'PERMISSIVE' AND qual IS NOT NULL AND with_check IS NOT NULL"
    )

    assert {name for (name,) in rows} == set(tenant_tables(owner_conn))


# R3 (the lookup indexes lead on tenant_id)
def test_every_tenant_table_has_an_index_leading_on_tenant_id(
    owner_conn: psycopg.Connection,
) -> None:
    rows = owner_conn.execute(
        "SELECT DISTINCT i.indrelid::regclass::text FROM pg_index i"
        " JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0]"
        " WHERE a.attname = 'tenant_id'"
    )

    assert {name for (name,) in rows} >= set(tenant_tables(owner_conn))
