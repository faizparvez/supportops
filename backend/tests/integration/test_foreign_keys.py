"""Composite foreign keys stop cross-tenant links, which RLS can't: FK checks bypass it (AC6)."""

from uuid import uuid4

import psycopg
import pytest
from psycopg import errors

from support.tenants import (
    TwoTenants,
    insert_approval,
    insert_chunk,
    insert_conversation,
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


# AC6 (the row itself is a valid tenant A row, so only the foreign key can refuse it)
def test_order_for_another_tenants_customer_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, two_tenants_with_job_bait.a.id)
        insert_order(
            owner_conn,
            order_id=uuid4(),
            tenant_id=two_tenants_with_job_bait.a.id,
            customer_id=two_tenants_with_job_bait.b1.id,
            number="VO-99999",
            placed_at=two_tenants_with_job_bait.now,
        )


# AC6
def test_item_for_another_tenants_order_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, two_tenants_with_job_bait.a.id)
        insert_item(
            owner_conn,
            item_id=uuid4(),
            tenant_id=two_tenants_with_job_bait.a.id,
            order_id=two_tenants_with_job_bait.b1.orders[0].id,
        )


# R5 (the cascade runs even though RLS is forced)
def test_deleting_a_user_deletes_their_orders_and_items(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    with app_conn.transaction():
        set_tenant(app_conn, two_tenants_with_job_bait.a.id)
        app_conn.execute("DELETE FROM users WHERE id = %s", (two_tenants_with_job_bait.a1.id,))
        orders = {row[0] for row in app_conn.execute("SELECT id FROM orders")}
        items = {row[0] for row in app_conn.execute("SELECT id FROM order_items")}

    kept = (*two_tenants_with_job_bait.a2.orders, *two_tenants_with_job_bait.a.expired_demo.orders)
    assert orders == {order.id for order in kept}
    assert items == {order.item_id for order in kept}


# Spec 03, AC4 (a valid tenant A chunk, except that its document is tenant B's)
def test_chunk_for_another_tenants_document_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_chunk(
            owner_conn,
            chunk_id=uuid4(),
            tenant_id=world.a.id,
            document_id=world.b.indexed_document.id,
            ordinal=5,
        )


# Spec 03, AC4
def test_job_for_another_tenants_document_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_job(
            owner_conn,
            job_id=uuid4(),
            tenant_id=world.a.id,
            document_id=world.b.indexed_document.id,
            status="done",
        )


# Spec 03, AC4 (R3: the cascade runs even though RLS is forced)
def test_deleting_a_document_deletes_its_chunks_and_jobs(
    app_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    a = two_tenants_with_job_bait.a
    assert a.bait is not None
    with app_conn.transaction():
        set_tenant(app_conn, a.id)
        app_conn.execute("DELETE FROM documents WHERE id = %s", (a.indexed_document.id,))
        chunks = {row[0] for row in app_conn.execute("SELECT id FROM chunks")}
        jobs = {row[0] for row in app_conn.execute("SELECT id FROM jobs")}

    assert chunks == set()
    assert jobs == {a.bait.queued.job_id, a.bait.expired.job_id}


# Spec 04, AC2 (a valid tenant A conversation, except that its customer is tenant B's)
def test_conversation_for_another_tenants_customer_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_conversation(
            owner_conn, conversation_id=uuid4(), tenant_id=world.a.id, customer_id=world.b1.id
        )


# Spec 04, AC2
def test_message_in_another_tenants_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_message(
            owner_conn,
            message_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.b.conversation.id,
        )


# Spec 04, AC2
def test_llm_call_for_another_tenants_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_llm_call(
            owner_conn,
            llm_call_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.b.conversation.id,
        )


# Spec 06, AC11 (a valid tenant A ticket, except that its conversation is tenant B's)
def test_ticket_for_another_tenants_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_ticket(
            owner_conn,
            ticket_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.b.conversation.id,
            customer_id=world.a1.id,
            category="human_request",
        )


# Spec 06, AC11 (a valid tenant A ticket, except that its customer is tenant B's)
def test_ticket_for_another_tenants_customer_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_ticket(
            owner_conn,
            ticket_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.a.conversation.id,
            customer_id=world.b1.id,
            category="human_request",
        )


# Spec 06, AC11 (a valid tenant A tool call, except that its conversation is tenant B's)
def test_tool_call_for_another_tenants_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_tool_call(
            owner_conn,
            tool_call_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.b.conversation.id,
        )


# Spec 06, R9: one ticket per (conversation, category), so a replayed node cannot duplicate it
def test_second_ticket_of_the_same_category_in_a_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.UniqueViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_ticket(
            owner_conn,
            ticket_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.a.conversation.id,
            customer_id=world.a1.id,
        )


# Spec 06, AC11 (a valid tenant A refund, except that its order is tenant B's)
def test_refund_for_another_tenants_order_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_refund(
            owner_conn,
            refund_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.a.conversation.id,
            order_id=world.b1.orders[0].id,
            customer_id=world.a1.id,
        )


# Spec 06, AC11 (a valid tenant A refund, except that its conversation is tenant B's)
def test_refund_for_another_tenants_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_refund(
            owner_conn,
            refund_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.b.conversation.id,
            order_id=world.a1.orders[1].id,
            customer_id=world.a1.id,
        )


# Spec 06, AC11 (a valid tenant A refund, except that its customer is tenant B's)
def test_refund_for_another_tenants_customer_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        insert_refund(
            owner_conn,
            refund_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.a.conversation.id,
            order_id=world.a1.orders[1].id,
            customer_id=world.b1.id,
        )


# Spec 06, AC11 (a valid tenant A approval, except that its refund is tenant B's)
def test_approval_for_another_tenants_refund_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    b_refund = uuid4()
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        # A second refund for tenant B that has no approval yet, so UNIQUE (refund_id) can't
        # fire first and only the composite key can refuse the row.
        set_tenant(owner_conn, world.b.id)
        insert_refund(
            owner_conn,
            refund_id=b_refund,
            tenant_id=world.b.id,
            conversation_id=world.b.conversation.id,
            order_id=world.b1.orders[1].id,
            customer_id=world.b1.id,
        )
        set_tenant(owner_conn, world.a.id)
        insert_approval(
            owner_conn,
            approval_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.a.conversation.id,
            refund_id=b_refund,
        )


# Spec 06, AC11 (a valid tenant A approval, except that its conversation is tenant B's)
def test_approval_for_another_tenants_conversation_is_refused(
    owner_conn: psycopg.Connection, two_tenants_with_job_bait: TwoTenants
) -> None:
    world = two_tenants_with_job_bait
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        refund_id = uuid4()
        insert_refund(
            owner_conn,
            refund_id=refund_id,
            tenant_id=world.a.id,
            conversation_id=world.a.conversation.id,
            order_id=world.a1.orders[1].id,
            customer_id=world.a1.id,
        )
        insert_approval(
            owner_conn,
            approval_id=uuid4(),
            tenant_id=world.a.id,
            conversation_id=world.b.conversation.id,
            refund_id=refund_id,
        )
