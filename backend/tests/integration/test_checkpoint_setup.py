"""The owner-role checkpoint setup (spec 06, AC27 first half, R1, R5).

`saver.setup()` creates the LangGraph tables, which have no tenant_id and no RLS. The app role
gets only the four row privileges it needs, and nothing on the migrations table, so a bug or an
injection through the API can't truncate or alter them.
"""

import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import SecretStr

pytestmark = pytest.mark.integration

DATA_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
ALL_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
ROW_PRIVILEGES = {"SELECT", "INSERT", "UPDATE", "DELETE"}


def privileges(conn: psycopg.Connection, table: str) -> set[str]:
    return {
        privilege
        for privilege in ALL_PRIVILEGES
        if conn.execute(
            "SELECT has_table_privilege('supportops_app', %s, %s)", (table, privilege)
        ).fetchone()
        == (True,)
    }


def test_migration_version_matches_the_installed_library(owner_conn: psycopg.Connection) -> None:
    row = owner_conn.execute("SELECT max(v) FROM checkpoint_migrations").fetchone()

    assert row == (len(AsyncPostgresSaver.MIGRATIONS) - 1,)


@pytest.mark.parametrize("table", DATA_TABLES)
def test_app_role_has_exactly_the_row_privileges(
    owner_conn: psycopg.Connection, table: str
) -> None:
    assert privileges(owner_conn, table) == ROW_PRIVILEGES


@pytest.mark.parametrize("table", DATA_TABLES)
def test_app_role_does_not_own_the_checkpoint_tables(
    owner_conn: psycopg.Connection, table: str
) -> None:
    owner = owner_conn.execute(
        "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE relname = %s AND relkind = 'r'",
        (table,),
    ).fetchone()

    assert owner is not None
    assert owner != ("supportops_app",)


def test_app_role_has_nothing_on_the_migrations_table(owner_conn: psycopg.Connection) -> None:
    assert privileges(owner_conn, "checkpoint_migrations") == set()


async def test_running_setup_twice_changes_nothing(
    owner_conn: psycopg.Connection, database_url: SecretStr
) -> None:
    from supportops.graph.runner import setup_checkpoints

    before = owner_conn.execute("SELECT v FROM checkpoint_migrations ORDER BY v").fetchall()
    grants_before = {table: privileges(owner_conn, table) for table in DATA_TABLES}

    await setup_checkpoints(database_url.get_secret_value())
    await setup_checkpoints(database_url.get_secret_value())

    assert owner_conn.execute("SELECT v FROM checkpoint_migrations ORDER BY v").fetchall() == before
    assert {table: privileges(owner_conn, table) for table in DATA_TABLES} == grants_before
