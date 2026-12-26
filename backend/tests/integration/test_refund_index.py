"""The refunds and approvals constraints, hit with raw SQL as the app role (AC11, AC13).

No application code runs here: these are the database's own last line of defence. A second open
refund for one order must fail on `uq_refunds_one_open` even if the code check (rule 5) is
bypassed, and the checks must refuse rows the service would never write.
"""

from uuid import uuid4

import psycopg
import pytest
from psycopg import errors

from support.tenants import (
    TwoTenants,
    insert_approval,
    insert_refund,
    set_tenant,
)

pytestmark = pytest.mark.integration


def extra_refund(world: TwoTenants, conn: psycopg.Connection, status: str, order_index: int = 0):
    """Insert another refund of tenant A's first customer; `order_index` 0 is already taken."""
    insert_refund(
        conn,
        refund_id=uuid4(),
        tenant_id=world.a.id,
        conversation_id=world.a.conversation.id,
        order_id=world.a1.orders[order_index].id,
        customer_id=world.a1.id,
        status=status,
    )


# AC13: the seeded refund is `requested` for order 0, so any open refund of it must collide.
@pytest.mark.parametrize("status", ["requested", "approved", "executed"])
def test_a_second_open_refund_for_one_order_hits_the_unique_index(
    app_conn: psycopg.Connection, two_tenants: TwoTenants, status: str
) -> None:
    with pytest.raises(errors.UniqueViolation) as raised, app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        extra_refund(two_tenants, app_conn, status)

    assert raised.value.diag.constraint_name == "uq_refunds_one_open"


def test_a_rejected_refund_does_not_count_as_open(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, two_tenants.a.id)
        extra_refund(two_tenants, app_conn, "rejected")  # no error
        extra_refund(two_tenants, app_conn, "rejected")  # and any number of them


def test_the_index_is_per_tenant_so_two_tenants_may_each_refund_their_own_order(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    # Both tenants already hold a `requested` refund (the fixtures): nothing collided.
    with app_conn.transaction():
        for tenant in (two_tenants.a, two_tenants.b):
            set_tenant(app_conn, tenant.id)
            row = app_conn.execute("SELECT count(*) FROM refunds").fetchone()
            assert row is not None and row[0] == 1


def refund_insert_error(app_conn: psycopg.Connection, world: TwoTenants, **override: object):
    """Insert a tenant A refund with raw SQL columns overridden; return the raised check error."""
    columns = {
        "amount_cents": 5000,
        "currency": "USD",
        "reason": "Wrong size",
        "status": "requested",
        "mock": True,
        "executed_at": None,
    }
    columns.update(override)
    with pytest.raises(errors.CheckViolation) as raised, app_conn.transaction():
        set_tenant(app_conn, world.a.id)
        app_conn.execute(
            "INSERT INTO refunds (id, tenant_id, conversation_id, order_id, customer_id,"
            " amount_cents, currency, reason, status, mock, executed_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                uuid4(),
                world.a.id,
                world.a.conversation.id,
                world.a1.orders[1].id,
                world.a1.id,
                columns["amount_cents"],
                columns["currency"],
                columns["reason"],
                columns["status"],
                columns["mock"],
                columns["executed_at"],
            ),
        )
    return raised.value


def test_a_real_money_refund_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    error = refund_insert_error(app_conn, two_tenants, mock=False)

    assert "mock" in (error.diag.constraint_name or "")


def test_a_501_character_reason_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    refund_insert_error(app_conn, two_tenants, reason="x" * 501)


def test_a_500_character_reason_is_accepted(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, two_tenants.a.id)
        insert_refund(
            app_conn,
            refund_id=uuid4(),
            tenant_id=two_tenants.a.id,
            conversation_id=two_tenants.a.conversation.id,
            order_id=two_tenants.a1.orders[1].id,
            customer_id=two_tenants.a1.id,
        )
        app_conn.execute("UPDATE refunds SET reason = %s", ("x" * 500,))


def test_a_zero_amount_is_refused(app_conn: psycopg.Connection, two_tenants: TwoTenants) -> None:
    refund_insert_error(app_conn, two_tenants, amount_cents=0)


def test_executed_at_on_a_refund_that_is_not_executed_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.CheckViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute("UPDATE refunds SET executed_at = now() WHERE status = 'requested'")


def test_an_unknown_refund_status_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    refund_insert_error(app_conn, two_tenants, status="refunded")


def test_a_pending_approval_with_a_decider_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.CheckViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute(
            "UPDATE approvals SET decided_by = %s, decided_at = now() WHERE status = 'pending'",
            (two_tenants.a1.id,),
        )


def test_a_decided_approval_without_a_decider_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.CheckViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute("UPDATE approvals SET status = 'approved'")


def test_completed_at_without_an_outcome_message_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.CheckViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute(
            "UPDATE approvals SET status = 'approved', decided_by = %s, decided_at = now(),"
            " completed_at = now()",
            (two_tenants.a1.id,),
        )


def test_a_pending_approval_cannot_be_completed(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.CheckViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute(
            "UPDATE approvals SET completed_at = now(), outcome_message_id = %s",
            (two_tenants.a.conversation.message_id,),
        )


def test_a_fully_decided_and_completed_approval_is_accepted(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with app_conn.transaction(force_rollback=True):
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute(
            "UPDATE approvals SET status = 'approved', decided_by = %s, decided_at = now(),"
            " decision_reason = 'ok', completed_at = now(), outcome_message_id = %s",
            (two_tenants.a1.id, two_tenants.a.conversation.message_id),
        )


def test_a_refund_has_at_most_one_approval(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.UniqueViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        insert_approval(
            app_conn,
            approval_id=uuid4(),
            tenant_id=two_tenants.a.id,
            conversation_id=two_tenants.a.conversation.id,
            refund_id=two_tenants.a.conversation.refund_id,
        )


def test_an_unknown_prior_status_is_refused(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.CheckViolation), app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute("UPDATE approvals SET prior_status = 'closed'")
