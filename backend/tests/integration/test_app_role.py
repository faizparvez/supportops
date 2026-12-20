"""The app role can't bypass RLS, and the migration refuses to run if it could (AC3, R8)."""

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy.exc import DBAPIError

from supportops.db.engine import to_libpq_url

pytestmark = pytest.mark.integration


# AC3
def test_app_role_has_no_dangerous_attribute(app_conn: psycopg.Connection) -> None:
    row = app_conn.execute(
        "SELECT rolname, rolsuper, rolbypassrls, rolcreatedb, rolcreaterole"
        " FROM pg_roles WHERE rolname = current_user"
    ).fetchone()

    assert row == ("supportops_app", False, False, False, False)


# AC3 (membership gives the same power through SET ROLE; Neon Console roles have one)
def test_app_role_is_not_a_member_of_a_role_that_bypasses_rls(
    app_conn: psycopg.Connection,
) -> None:
    rows = app_conn.execute(
        "SELECT rolname FROM pg_roles"
        " WHERE (rolsuper OR rolbypassrls) AND pg_has_role(current_user, oid, 'MEMBER')"
    ).fetchall()

    assert rows == []


# AC3 (an owner could disable RLS on its own table)
def test_app_role_owns_no_table(app_conn: psycopg.Connection) -> None:
    owned = app_conn.execute(
        "SELECT relname FROM pg_class WHERE relowner = current_user::regrole"
    ).fetchall()
    total = app_conn.execute(
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
    ).fetchone()

    assert owned == []
    assert total is not None and total[0] >= 5, "no tables to check"


@contextmanager
def broken_role(superuser_url: SecretStr, break_sql: str, restore_sql: str) -> Iterator[None]:
    """Damage the app role for one migration run, and always put it back."""
    with psycopg.connect(to_libpq_url(superuser_url.get_secret_value()), autocommit=True) as conn:
        conn.execute(break_sql)  # type: ignore[call-overload]
        try:
            yield
        finally:
            conn.execute(restore_sql)  # type: ignore[call-overload]


# AC3, CI only: changing another role's attributes needs a superuser.
@pytest.mark.parametrize(
    ("break_sql", "restore_sql", "message"),
    [
        (
            "ALTER ROLE supportops_app RENAME TO supportops_app_renamed",
            "ALTER ROLE supportops_app_renamed RENAME TO supportops_app",
            r"supportops_app does not exist.*with SQL",
        ),
        (
            "ALTER ROLE supportops_app BYPASSRLS",
            "ALTER ROLE supportops_app NOBYPASSRLS",
            r"can bypass row-level security.*NOSUPERUSER NOBYPASSRLS",
        ),
        (
            "GRANT postgres TO supportops_app",
            "REVOKE postgres FROM supportops_app",
            r"can bypass row-level security.*Neon Console",
        ),
    ],
    ids=["missing", "bypassrls", "member-of-superuser"],
)
def test_migration_refuses_an_unsafe_app_role(
    superuser_database_url: SecretStr,
    database_url: SecretStr,
    alembic_config: Config,
    break_sql: str,
    restore_sql: str,
    message: str,
) -> None:
    command.downgrade(alembic_config, "base")
    try:
        with (
            broken_role(superuser_database_url, break_sql, restore_sql),
            pytest.raises(DBAPIError, match=f"(?s){message}"),
        ):
            command.upgrade(alembic_config, "head")
    finally:
        command.upgrade(alembic_config, "head")
