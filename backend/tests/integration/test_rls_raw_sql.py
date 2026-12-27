"""RLS alone, with no application code: raw SQL as the app role.

M1: AC4, AC10, R6, R7. Spec 03 adds documents, chunks and jobs (AC2, AC3) through TENANT_TABLES.
Spec 04 adds conversations, messages and llm_calls (AC1, AC2) the same way, and spec 06 adds
tickets, tool_calls, refunds and approvals (AC11).
"""

from uuid import uuid4

import psycopg
import pytest
from psycopg import errors, sql

from support.leaks import LeakCounter
from support.tenants import (
    TENANT_TABLES,
    TwoTenants,
    insert_approval,
    insert_chunk,
    insert_conversation,
    insert_document,
    insert_item,
    insert_job,
    insert_llm_call,
    insert_message,
    insert_order,
    insert_refund,
    insert_ticket,
    insert_tool_call,
    set_tenant,
)

pytestmark = pytest.mark.integration

each_table = pytest.mark.parametrize("table", TENANT_TABLES)


def query(template: str, table: str) -> sql.Composed:
    return sql.SQL(template).format(sql.Identifier(table))  # type: ignore[arg-type]


def insert_for_b(conn: psycopg.Connection, world: TwoTenants, table: str) -> None:
    """A valid tenant B row: only the policy can refuse it."""
    if table == "users":
        conn.execute(
            "INSERT INTO users (id, tenant_id, email, role) VALUES (%s, %s, %s, 'customer')",
            (uuid4(), world.b.id, "new@customer.example"),
        )
    elif table == "orders":
        insert_order(
            conn,
            order_id=uuid4(),
            tenant_id=world.b.id,
            customer_id=world.b1.id,
            number="VO-99999",
            placed_at=world.now,
        )
    elif table == "order_items":
        insert_item(conn, item_id=uuid4(), tenant_id=world.b.id, order_id=world.b1.orders[0].id)
    elif table == "documents":
        insert_document(conn, document_id=uuid4(), tenant_id=world.b.id, status="queued")
    elif table == "chunks":
        insert_chunk(
            conn,
            chunk_id=uuid4(),
            tenant_id=world.b.id,
            document_id=world.b.indexed_document.id,
            ordinal=1,
        )
    elif table == "jobs":
        insert_job(
            conn,
            job_id=uuid4(),
            tenant_id=world.b.id,
            document_id=world.b.indexed_document.id,
            status="done",
        )
    elif table == "conversations":
        insert_conversation(
            conn, conversation_id=uuid4(), tenant_id=world.b.id, customer_id=world.b1.id
        )
    elif table == "messages":
        insert_message(
            conn, message_id=uuid4(), tenant_id=world.b.id, conversation_id=world.b.conversation.id
        )
    elif table == "llm_calls":
        insert_llm_call(
            conn,
            llm_call_id=uuid4(),
            tenant_id=world.b.id,
            conversation_id=world.b.conversation.id,
        )
    elif table == "tickets":
        insert_ticket(
            conn,
            ticket_id=uuid4(),
            tenant_id=world.b.id,
            conversation_id=world.b.conversation.id,
            customer_id=world.b1.id,
            category="human_request",
        )
    elif table == "tool_calls":
        insert_tool_call(
            conn,
            tool_call_id=uuid4(),
            tenant_id=world.b.id,
            conversation_id=world.b.conversation.id,
        )
    elif table == "refunds":
        insert_refund(
            conn,
            refund_id=uuid4(),
            tenant_id=world.b.id,
            conversation_id=world.b.conversation.id,
            order_id=world.b1.orders[1].id,
            customer_id=world.b1.id,
        )
    elif table == "approvals":
        # Tenant B's refund already has an approval, but the policy check comes first.
        insert_approval(
            conn,
            approval_id=uuid4(),
            tenant_id=world.b.id,
            conversation_id=world.b.conversation.id,
            refund_id=world.b.conversation.refund_id,
        )
    else:
        raise AssertionError(f"no tenant B insert for {table}")


# AC4
@each_table
@pytest.mark.parametrize(
    "statement",
    ["SELECT id FROM {}", "UPDATE {} SET id = id RETURNING id", "DELETE FROM {} RETURNING id"],
    ids=["select", "update", "delete"],
)
def test_statement_without_where_touches_only_the_set_tenant(
    app_conn: psycopg.Connection,
    two_tenants_with_job_bait: TwoTenants,
    leak_counter: LeakCounter,
    table: str,
    statement: str,
) -> None:
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, two_tenants_with_job_bait.a.id)
        touched = {row[0] for row in app_conn.execute(query(statement, table))}

    probe = f"raw SQL: {statement.split()[0]} {table}"
    assert leak_counter.record(probe, touched, two_tenants_with_job_bait.b.ids(table)) == 0
    assert touched == two_tenants_with_job_bait.a.ids(table), (
        "tenant A must still reach all its own rows"
    )


# AC4
@each_table
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE {} SET id = id WHERE tenant_id = %s RETURNING id",
        "DELETE FROM {} WHERE tenant_id = %s RETURNING id",
    ],
    ids=["update", "delete"],
)
def test_writes_aimed_at_tenant_b_affect_no_rows(
    app_conn: psycopg.Connection,
    two_tenants_with_job_bait: TwoTenants,
    leak_counter: LeakCounter,
    table: str,
    statement: str,
) -> None:
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, two_tenants_with_job_bait.a.id)
        cursor = app_conn.execute(query(statement, table), (two_tenants_with_job_bait.b.id,))
        touched = {row[0] for row in cursor}

    probe = f"raw SQL: {statement.split()[0]} {table} of tenant B"
    assert leak_counter.record(probe, touched, two_tenants_with_job_bait.b.ids(table)) == 0
    assert cursor.rowcount == 0


# AC4 (the message tells a policy refusal from a missing privilege, which has the same SQLSTATE)
@each_table
def test_insert_for_another_tenant_is_refused(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants, table: str
) -> None:
    with (
        pytest.raises(errors.InsufficientPrivilege, match="row-level security"),
        app_conn.transaction(),
    ):
        set_tenant(app_conn, two_tenants_with_job_bait.a.id)
        insert_for_b(app_conn, two_tenants_with_job_bait, table)


# AC4 (R6: WITH CHECK also covers the new version of an updated row)
def test_row_cannot_be_moved_to_another_tenant(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    with (
        pytest.raises(errors.InsufficientPrivilege, match="row-level security"),
        app_conn.transaction(),
    ):
        set_tenant(app_conn, two_tenants_with_job_bait.a.id)
        app_conn.execute("UPDATE order_items SET tenant_id = %s", (two_tenants_with_job_bait.b.id,))


# R6 (missing on a new connection; empty on a reused one, after a transaction-local setting ends)
@each_table
@pytest.mark.parametrize("context", [None, ""], ids=["missing", "empty"])
def test_without_a_tenant_there_are_no_rows_and_no_inserts(
    app_conn: psycopg.Connection,
    two_tenants_with_job_bait: TwoTenants,
    leak_counter: LeakCounter,
    table: str,
    context: str | None,
) -> None:
    everything = two_tenants_with_job_bait.a.ids(table) | two_tenants_with_job_bait.b.ids(table)
    with app_conn.transaction():
        if context is not None:
            set_tenant(app_conn, context)
        seen = {row[0] for row in app_conn.execute(query("SELECT id FROM {}", table))}

    probe = f"raw SQL: SELECT {table}, {'empty' if context == '' else 'missing'} tenant"
    assert leak_counter.record(probe, seen, everything) == 0
    assert seen == set()

    with (
        pytest.raises(errors.InsufficientPrivilege, match="row-level security"),
        app_conn.transaction(),
    ):
        if context is not None:
            set_tenant(app_conn, context)
        insert_for_b(app_conn, two_tenants_with_job_bait, table)


# AC10 (R7: login has to find a tenant by slug before any tenant is set)
def test_app_role_can_read_tenants_without_context(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    ids = {row[0] for row in app_conn.execute("SELECT id FROM tenants")}

    assert ids == {two_tenants_with_job_bait.a.id, two_tenants_with_job_bait.b.id}


# AC10
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO tenants (id, name, slug) VALUES (gen_random_uuid(), 'x', 'x')",
        "UPDATE tenants SET name = 'x'",
        "DELETE FROM tenants",
    ],
    ids=["insert", "update", "delete"],
)
def test_app_role_cannot_write_tenants(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants, statement: str
) -> None:
    with pytest.raises(errors.InsufficientPrivilege, match="permission denied"):
        app_conn.execute(statement)  # type: ignore[call-overload]


# Design "Grants": TRUNCATE ignores RLS, so the app role must not have it. rate_counters has no
# tenant, but a TRUNCATE there would reset every limit (spec 04, AC1).
@pytest.mark.parametrize("table", (*TENANT_TABLES, "rate_counters"))
def test_app_role_cannot_truncate(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants, table: str
) -> None:
    with pytest.raises(errors.InsufficientPrivilege, match="permission denied"):
        app_conn.execute(query("TRUNCATE {} CASCADE", table))
