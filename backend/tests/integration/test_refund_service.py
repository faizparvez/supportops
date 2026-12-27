"""The refund service: the one transaction that creates a refund, and the only code that
executes one (spec 06, R18-R21, R25, R27, R28; AC13, AC17, AC29, AC34, AC37).

Real database and real RLS. The graph is not involved: these tests call the service functions
the graph nodes will call, so a failure points at the service and not at routing.
"""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.tenants import TwoTenants, insert_conversation, set_tenant
from supportops.graph.tools import CustomerScope
from supportops.refunds import service, templates
from supportops.refunds.policy import ItemFacts, OrderFacts, PolicyResult, check_refund_policy
from supportops.refunds.service import (
    AlreadyExecuted,
    Conflict,
    Created,
    Executed,
    Refused,
    Replayed,
)

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)


def clock() -> datetime:
    return NOW


def scope_of(world: TwoTenants) -> CustomerScope:
    return CustomerScope(tenant_id=world.a.id, customer_id=world.a1.id)


def facts_of(world: TwoTenants, index: int) -> OrderFacts:
    """Tenant A's first customer's order `index`; index 0 already has the fixture's refund."""
    return OrderFacts(
        id=world.a1.orders[index].id,
        order_number=f"VO-1000{index + 1}",
        status="delivered",
        delivered_at=NOW,
        total_cents=5000,
        currency="USD",
    )


def eligible(order: OrderFacts, conversation_id: UUID) -> PolicyResult:
    items = [
        ItemFacts(sku="SKU-1", name="Canvas sneaker", qty=1, price_cents=5000, final_sale=False)
    ]
    return check_refund_policy(order, items, NOW, open_refunds=[], conversation_id=conversation_id)


def reply_text(order: OrderFacts, policy: PolicyResult) -> Any:
    return lambda _refund_id: templates.awaiting_review(order, policy.amount_cents)


async def request(
    engine: AsyncEngine,
    world: TwoTenants,
    *,
    index: int = 1,
    conversation_id: UUID | None = None,
    reason: str = "Wrong size",
) -> Any:
    conversation_id = conversation_id or world.a.conversation.id
    order = facts_of(world, index)
    policy = eligible(order, conversation_id)
    return await service.request_refund(
        engine,
        scope_of(world),
        conversation_id,
        order,
        policy,
        reason,
        reply_text(order, policy),
    )


def rows(conn: psycopg.Connection, world: TwoTenants, query: str, *params: object) -> list[tuple]:
    """Tenant A's rows by owner SQL (the owner is also under forced RLS, so set the tenant)."""
    with conn.transaction():
        set_tenant(conn, world.a.id)
        return conn.execute(query, params).fetchall()  # type: ignore[arg-type]


def count(conn: psycopg.Connection, world: TwoTenants, query: str, *params: object) -> int:
    return rows(conn, world, query, *params)[0][0]


def tool_rows(conn: psycopg.Connection, world: TwoTenants, name: str) -> list[tuple]:
    return rows(
        conn,
        world,
        "SELECT status, result_summary FROM tool_calls WHERE tool_name = %s AND tenant_id = %s",
        name,
        world.a.id,
    )


def set_decision(conn: psycopg.Connection, world: TwoTenants, status: str) -> None:
    """Decide the fixture's approval and refund as an admin would (owner SQL, checks apply)."""
    with conn.transaction():
        set_tenant(conn, world.a.id)
        conn.execute(
            "UPDATE approvals SET status = %s, decided_by = %s, decided_at = now(),"
            " decision_reason = 'because' WHERE id = %s",
            (status, world.a1.id, world.a.conversation.approval_id),
        )
        conn.execute(
            "UPDATE refunds SET status = %s WHERE id = %s",
            (status, world.a.conversation.refund_id),
        )


def refund_status(conn: psycopg.Connection, world: TwoTenants) -> str:
    return rows(
        conn, world, "SELECT status FROM refunds WHERE id = %s", world.a.conversation.refund_id
    )[0][0]


async def execute(engine: AsyncEngine, world: TwoTenants) -> Any:
    return await service.execute_mock_refund(
        engine, world.a.id, world.a.conversation.approval_id, world.a.conversation.id, clock
    )


# ---------- request_refund ----------


# AC13, AC14 (one transaction: refund, approval, status, audit row and the message together)
async def test_an_eligible_request_creates_everything_in_one_transaction(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    messages_before = count(
        owner_conn, world, "SELECT count(*) FROM messages WHERE tenant_id = %s", world.a.id
    )

    outcome = await request(app_engine, world)

    assert isinstance(outcome, Created)
    refunds = rows(
        owner_conn,
        world,
        "SELECT id, status, amount_cents, currency, reason, mock FROM refunds WHERE order_id = %s",
        world.a1.orders[1].id,
    )
    assert refunds == [(outcome.refund_id, "requested", 5000, "USD", "Wrong size", True)]
    approvals = rows(
        owner_conn,
        world,
        "SELECT status, prior_status, policy_result->>'eligible', decided_by FROM approvals"
        " WHERE refund_id = %s",
        outcome.refund_id,
    )
    assert approvals == [("pending", "active", "true", None)]
    status = rows(
        owner_conn,
        world,
        "SELECT status FROM conversations WHERE id = %s",
        world.a.conversation.id,
    )
    assert status == [("awaiting_approval",)]
    assert tool_rows(owner_conn, world, "request_refund")[0][0] == "ok"
    assert len(tool_rows(owner_conn, world, "request_refund")) == 1
    message = rows(
        owner_conn,
        world,
        "SELECT role, content FROM messages WHERE id = %s",
        outcome.message_id,
    )
    assert message == [("assistant", templates.awaiting_review(facts_of(world, 1), 5000))]
    assert (
        count(owner_conn, world, "SELECT count(*) FROM messages WHERE tenant_id = %s", world.a.id)
        == messages_before + 1
    )


# AC15 of the design: an escalated conversation returns to `escalated` afterwards (AC35)
async def test_prior_status_is_remembered_for_an_escalated_conversation(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    with owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        owner_conn.execute(
            "UPDATE conversations SET status = 'escalated' WHERE id = %s",
            (world.a.conversation.id,),
        )

    outcome = await request(app_engine, world)

    assert isinstance(outcome, Created)
    prior = rows(
        owner_conn,
        world,
        "SELECT prior_status FROM approvals WHERE refund_id = %s",
        outcome.refund_id,
    )
    assert prior == [("escalated",)]


# AC29, AC34 (a re-run while `requested` finds the rows and inserts nothing, not even a message)
async def test_a_replay_inserts_nothing(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    first = await request(app_engine, world)
    assert isinstance(first, Created)
    messages = count(
        owner_conn, world, "SELECT count(*) FROM messages WHERE tenant_id = %s", world.a.id
    )
    tools = count(
        owner_conn, world, "SELECT count(*) FROM tool_calls WHERE tenant_id = %s", world.a.id
    )

    again = await request(app_engine, world)

    assert isinstance(again, Replayed)
    assert (again.refund_id, again.approval_id) == (first.refund_id, first.approval_id)
    assert (
        count(owner_conn, world, "SELECT count(*) FROM refunds WHERE tenant_id = %s", world.a.id)
        == 2
    )  # fixture + this one
    assert (
        count(owner_conn, world, "SELECT count(*) FROM approvals WHERE tenant_id = %s", world.a.id)
        == 2
    )
    assert (
        count(owner_conn, world, "SELECT count(*) FROM messages WHERE tenant_id = %s", world.a.id)
        == messages
    )
    assert (
        count(owner_conn, world, "SELECT count(*) FROM tool_calls WHERE tenant_id = %s", world.a.id)
        == tools
    )


# AC13 (the order's open refund belongs to the fixture's conversation, so this is rule 5)
async def test_another_conversations_open_refund_is_a_conflict(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    other = uuid4()
    _conversation(owner_conn, world, other)
    refunds_before = count(
        owner_conn, world, "SELECT count(*) FROM refunds WHERE tenant_id = %s", world.a.id
    )

    outcome = await request(app_engine, world, index=0, conversation_id=other)

    assert isinstance(outcome, Conflict)
    assert (
        count(owner_conn, world, "SELECT count(*) FROM refunds WHERE tenant_id = %s", world.a.id)
        == refunds_before
    )


def _conversation(conn: psycopg.Connection, world: TwoTenants, conversation_id: UUID) -> None:
    with conn.transaction():
        set_tenant(conn, world.a.id)
        insert_conversation(
            conn, conversation_id=conversation_id, tenant_id=world.a.id, customer_id=world.a1.id
        )


# AC13 (the unique index decides the race: exactly one of two simultaneous requests wins)
async def test_two_concurrent_requests_for_one_order_leave_one_refund(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    other = uuid4()
    _conversation(owner_conn, world, other)

    first, second = await asyncio.gather(
        request(app_engine, world),
        request(app_engine, world, conversation_id=other),
    )

    assert sorted(type(o).__name__ for o in (first, second)) == ["Conflict", "Created"]
    assert (
        count(
            owner_conn,
            world,
            "SELECT count(*) FROM refunds WHERE order_id = %s",
            world.a1.orders[1].id,
        )
        == 1
    )


# AC29 (a rejected refund falls outside the unique index: a new request adds new rows)
async def test_a_request_after_a_rejection_adds_new_rows_and_keeps_the_old(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    first = await request(app_engine, world)
    assert isinstance(first, Created)
    with owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        owner_conn.execute(
            "UPDATE approvals SET status = 'rejected', decided_by = %s, decided_at = now()"
            " WHERE id = %s",
            (world.a1.id, first.approval_id),
        )
        owner_conn.execute(
            "UPDATE refunds SET status = 'rejected' WHERE id = %s", (first.refund_id,)
        )

    second = await request(app_engine, world)

    assert isinstance(second, Created)
    assert second.refund_id != first.refund_id
    statuses = rows(
        owner_conn,
        world,
        "SELECT status FROM refunds WHERE order_id = %s ORDER BY status",
        world.a1.orders[1].id,
    )
    assert statuses == [("rejected",), ("requested",)]
    assert (
        count(
            owner_conn,
            world,
            "SELECT count(*) FROM approvals WHERE refund_id = ANY(%s)",
            [first.refund_id, second.refund_id],
        )
        == 2
    )


# AC37 (the service cuts an over-long reason, so the CHECK never turns it into a 500 error)
async def test_a_700_character_reason_is_stored_as_500(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    outcome = await request(app_engine, two_tenants, reason="x" * 700)

    assert isinstance(outcome, Created)
    stored = rows(
        owner_conn,
        two_tenants,
        "SELECT char_length(reason) FROM refunds WHERE id = %s",
        outcome.refund_id,
    )
    assert stored == [(500,)]


# ---------- execute_mock_refund ----------


# AC17 (nothing but an approved, decided approval moves a refund to `executed`)
@pytest.mark.parametrize("decision", [None, "rejected"])
async def test_execute_refuses_a_pending_or_rejected_approval(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    decision: str | None,
) -> None:
    world = two_tenants
    if decision:
        set_decision(owner_conn, world, decision)
    status_before = refund_status(owner_conn, world)

    outcome = await execute(app_engine, world)

    assert isinstance(outcome, Refused)
    assert refund_status(owner_conn, world) == status_before
    assert [r[0] for r in tool_rows(owner_conn, world, "execute_mock_refund")] == ["refused"]


@pytest.fixture
def undecided_approval_allowed(owner_conn: psycopg.Connection) -> Iterator[None]:
    """Drop the check that stops `approved` without a decider, so the code's own guard is tested.

    Restored in `finally` after resetting the row, because ADD CONSTRAINT validates every row.
    """
    owner_conn.execute("ALTER TABLE approvals DROP CONSTRAINT ck_approvals_decided_together")
    try:
        yield
    finally:
        owner_conn.execute("TRUNCATE tenants CASCADE")
        owner_conn.execute(
            "ALTER TABLE approvals ADD CONSTRAINT ck_approvals_decided_together"
            " CHECK ((status = 'pending') = (decided_by IS NULL AND decided_at IS NULL))"
        )


# AC17 (the database's check is the first guard; the code must not rely on it alone)
async def test_execute_refuses_an_approved_approval_with_no_decider(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    undecided_approval_allowed: None,
) -> None:
    world = two_tenants
    with owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        owner_conn.execute(
            "UPDATE approvals SET status = 'approved' WHERE id = %s",
            (world.a.conversation.approval_id,),
        )
        owner_conn.execute(
            "UPDATE refunds SET status = 'approved' WHERE id = %s",
            (world.a.conversation.refund_id,),
        )

    outcome = await execute(app_engine, world)

    assert isinstance(outcome, Refused)
    assert refund_status(owner_conn, world) == "approved"
    assert [r[0] for r in tool_rows(owner_conn, world, "execute_mock_refund")] == ["refused"]


# AC17, AC21 (approved becomes executed, with its audit row in the same transaction)
async def test_an_approved_refund_is_executed_once(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    set_decision(owner_conn, world, "approved")

    first = await execute(app_engine, world)
    second = await execute(app_engine, world)

    assert isinstance(first, Executed) and first.amount_cents == 5000
    assert isinstance(second, AlreadyExecuted)
    executed = rows(
        owner_conn,
        world,
        "SELECT status, executed_at FROM refunds WHERE id = %s",
        world.a.conversation.refund_id,
    )
    assert executed == [("executed", NOW)]
    assert [r[0] for r in tool_rows(owner_conn, world, "execute_mock_refund")] == ["ok"]


# AC17 (G7: the audit row and the update commit together, or neither does)
async def test_a_failing_audit_insert_leaves_the_refund_approved(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = two_tenants
    set_decision(owner_conn, world, "approved")

    async def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError("audit insert failed")

    monkeypatch.setattr(service, "record_tool_call", broken)
    with pytest.raises(RuntimeError, match="audit insert failed"):
        await execute(app_engine, world)

    assert refund_status(owner_conn, world) == "approved"
    assert tool_rows(owner_conn, world, "execute_mock_refund") == []
    monkeypatch.undo()
    assert isinstance(await execute(app_engine, world), Executed)


# ---------- complete_outcome ----------


# AC20 (the outcome message is saved once; a replay gets None and adds nothing)
async def test_complete_outcome_saves_the_message_once(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    set_decision(owner_conn, world, "approved")
    messages = count(
        owner_conn, world, "SELECT count(*) FROM messages WHERE tenant_id = %s", world.a.id
    )

    message_id = await service.complete_outcome(
        app_engine, world.a.id, world.a.conversation.approval_id, "Your refund was approved."
    )
    again = await service.complete_outcome(
        app_engine, world.a.id, world.a.conversation.approval_id, "Your refund was approved."
    )

    assert message_id is not None and again is None
    assert (
        count(owner_conn, world, "SELECT count(*) FROM messages WHERE tenant_id = %s", world.a.id)
        == messages + 1
    )
    saved = rows(
        owner_conn,
        world,
        "SELECT a.completed_at IS NOT NULL, a.outcome_message_id, m.content, c.status"
        " FROM approvals a JOIN messages m ON m.id = a.outcome_message_id"
        " JOIN conversations c ON c.id = a.conversation_id WHERE a.id = %s",
        world.a.conversation.approval_id,
    )
    assert saved == [(True, message_id, "Your refund was approved.", "active")]


# AC35 (the conversation goes back to the status it had before the refund)
async def test_complete_outcome_restores_an_escalated_conversation(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    world = two_tenants
    set_decision(owner_conn, world, "rejected")
    with owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        owner_conn.execute(
            "UPDATE approvals SET prior_status = 'escalated' WHERE id = %s",
            (world.a.conversation.approval_id,),
        )
        owner_conn.execute(
            "UPDATE conversations SET status = 'awaiting_approval' WHERE id = %s",
            (world.a.conversation.id,),
        )

    await service.complete_outcome(app_engine, world.a.id, world.a.conversation.approval_id, "No.")

    status = rows(
        owner_conn, world, "SELECT status FROM conversations WHERE id = %s", world.a.conversation.id
    )
    assert status == [("escalated",)]
