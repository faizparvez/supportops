"""The admin approvals queue and the decision route (spec 06, R24-R30, R33).

AC17-AC19, AC21, AC22, AC30, AC37. Only the models are fake. The refunds are created by a real
graph turn, then decided over HTTP by the real routes, runner, lock and database.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, insert_admin, session_token, use_session
from support.chat import (
    NOW,
    add_chat_chunks,
    chat_classifier_pool,
    chat_services,
    chat_settings,
    messages_of,
    new_conversation,
)
from support.graph import thread_rows, turn_context
from support.llms import ScriptedChatModel, details_steps, intent_steps
from support.tenants import SeededUser, TwoTenants, insert_approval, insert_refund, set_tenant
from supportops.auth.tokens import create_session_token
from supportops.chat.lock import build_lock_engine, try_lock_conversation
from supportops.config import Settings
from supportops.db.models import User
from supportops.graph.runner import GraphRunner, TurnInput
from supportops.refunds import templates
from supportops.refunds.policy import OrderFacts

pytestmark = pytest.mark.integration

ORDER = "VO-10002"
FACTS = OrderFacts(
    id=None,  # type: ignore[arg-type]  # only number and currency reach the templates
    order_number=ORDER,
    status="delivered",
    delivered_at=None,
    total_cents=5000,
    currency="USD",
)
QUEUE_FIELDS = {
    "id",
    "status",
    "created_at",
    "decided_at",
    "decision_reason",
    "needs_retry",
    "order_number",
    "currency",
    "amount_cents",
    "refund_reason",
    "refund_status",
    "items",
    "policy_result",
}


class Scene:
    """Tenant A with a real admin, two customers who can each have a refund waiting."""

    def __init__(
        self,
        engine: AsyncEngine,
        conn: psycopg.Connection,
        runner: GraphRunner,
        world: TwoTenants,
        settings: Settings,
    ) -> None:
        self.engine, self.conn, self.runner = engine, conn, runner
        self.world, self.settings = world, settings
        self.admin_id = insert_admin(conn, world.a.id, email="admin@a.example")
        self.admin_b_id = insert_admin(conn, world.b.id, email="admin@b.example")
        self.conversations: dict[UUID, UUID] = {}

    def make_delivered(self, user: SeededUser, number: str = ORDER) -> None:
        with self.conn.transaction():
            set_tenant(self.conn, self.world.a.id)
            self.conn.execute(
                "UPDATE orders SET status = 'delivered', delivered_at = %s"
                " WHERE tenant_id = %s AND order_number = %s AND customer_id = %s",
                (NOW - timedelta(days=5), self.world.a.id, number, user.id),
            )

    async def waiting_refund(self, user: SeededUser | None = None) -> UUID:
        """Run a real refund turn for this customer and return the pending approval's id."""
        user = user or self.world.a1
        self.make_delivered(user)
        services = chat_services(
            self.settings,
            [ScriptedChatModel(pieces=["x"])],
            classifier=intent_steps("refund", repeat_last=True),
            classifier_pool=chat_classifier_pool(),
            details=details_steps({"order_number": ORDER, "reason": "too small"}),
        )
        conversation = await new_conversation(self.engine, self.world.a.id, user)
        context = turn_context(self.engine, self.settings, services, conversation, user)
        events = [
            e
            async for e in self.runner.run_turn(conversation, TurnInput("refund VO-10002"), context)
        ]
        assert type(events[-2]).__name__ == "AwaitingApprovalEvent"
        [row] = self.rows(
            "SELECT id FROM approvals WHERE tenant_id = %s AND conversation_id = %s",
            conversation.id,
        )
        self.conversations[row[0]] = conversation.id
        return UUID(str(row[0]))

    def rows(self, sql: str, *params: object, tenant: UUID | None = None) -> list[tuple[Any, ...]]:
        tenant = tenant or self.world.a.id
        with self.conn.transaction():
            set_tenant(self.conn, tenant)
            return self.conn.execute(sql, (tenant, *params)).fetchall()  # type: ignore[arg-type]

    def approval(self, approval_id: UUID) -> tuple[Any, ...]:
        [row] = self.rows(
            "SELECT a.status, r.status, a.completed_at, a.decided_by, r.executed_at, r.updated_at"
            " FROM approvals a JOIN refunds r ON r.id = a.refund_id AND r.tenant_id = a.tenant_id"
            " WHERE a.tenant_id = %s AND a.id = %s",
            approval_id,
        )
        return row

    def counts(self, conversation_id: UUID) -> dict[str, int]:
        out: dict[str, int] = {}
        for table in ("messages", "llm_calls", "tool_calls"):
            [row] = self.rows(
                f"SELECT count(*) FROM {table} WHERE tenant_id = %s AND conversation_id = %s",  # noqa: S608
                conversation_id,
            )
            out[table] = row[0]
        return out

    def messages(self, approval_id: UUID) -> list[dict[str, Any]]:
        return messages_of(self.conn, self.world.a.id, self.conversations[approval_id])

    def admin_token(self, *, tenant: UUID | None = None, user: UUID | None = None) -> str:
        tenant = tenant or self.world.a.id
        user = user or (self.admin_b_id if tenant == self.world.b.id else self.admin_id)
        return session_token(self.settings, role="admin", tenant_id=tenant, user_id=user)

    def make_demo(self, *users: UUID) -> None:
        """Turn these users into live demo accounts (the demo admin's scope needs them)."""
        with self.conn.transaction():
            set_tenant(self.conn, self.world.a.id)
            for user in users:
                self.conn.execute(
                    "UPDATE users SET is_demo = true, expires_at = %s WHERE id = %s",
                    (datetime.now(UTC) + timedelta(hours=12), user),
                )

    def demo_admin_token(self, customer: SeededUser | None) -> str:
        """A demo admin's session, scoped to this customer or to nobody."""
        admin_id = insert_admin(self.conn, self.world.a.id, email=f"demo-{uuid4().hex}@a.example")
        with self.conn.transaction():
            set_tenant(self.conn, self.world.a.id)
            self.conn.execute("UPDATE users SET is_demo = true WHERE id = %s", (admin_id,))
        admin = User(id=admin_id, tenant_id=self.world.a.id, role="admin")
        claim = (
            User(
                id=customer.id,
                tenant_id=self.world.a.id,
                role="customer",
                expires_at=datetime.now(UTC) + timedelta(hours=12),
            )
            if customer
            else None
        )
        return create_session_token(admin, self.settings, datetime.now(UTC), demo_customer=claim)[0]


@pytest.fixture
async def scene(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    graph_runner: GraphRunner,
    app_database_url: SecretStr,
) -> Scene:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings(
        app_database_url=app_database_url,
        chat_messages_per_ip_per_hour=1000,
        chat_messages_per_ip_per_day=1000,
    )
    return Scene(app_engine, owner_conn, graph_runner, two_tenants, settings)


@asynccontextmanager
async def admin_client(
    scene: Scene, token: str | None = None
) -> AsyncIterator[tuple[AsyncClient, FastAPI]]:
    from supportops.main import create_app

    app = create_app(
        scene.settings,
        chat_services=chat_services(scene.settings, [ScriptedChatModel(pieces=["x"])]),
        clock=lambda: NOW,
    )
    try:
        async with api_client(app) as client:
            use_session(client, token or scene.admin_token())
            yield client, app
    finally:
        await app.state.database.engine.dispose()


async def decide(
    client: AsyncClient,
    approval_id: UUID,
    decision: str = "approve",
    reason: str = "Looks fine",
    **extra: Any,
) -> Response:
    return await client.post(
        f"/admin/approvals/{approval_id}/decision",
        headers=await csrf_headers(client),
        json={"decision": decision, "reason": reason, **extra},
    )


async def queue(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/admin/approvals")
    assert response.status_code == 200
    rows: list[dict[str, Any]] = response.json()
    return rows


# ---------------------------------------------------------------------------- the queue


# AC18 (the design's fields; the order, the items and the five rule results are what the admin
# needs to decide)
async def test_the_queue_shows_what_an_admin_needs_to_decide(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()

    async with admin_client(scene) as (client, _):
        rows = await queue(client)

    mine = [r for r in rows if r["id"] == str(approval_id)]
    assert len(mine) == 1
    [row] = mine
    assert set(row) == QUEUE_FIELDS
    assert (row["status"], row["refund_status"], row["needs_retry"]) == (
        "pending",
        "requested",
        False,
    )
    assert (row["order_number"], row["currency"], row["amount_cents"]) == (ORDER, "USD", 5000)
    assert row["refund_reason"] == "too small"
    assert row["decided_at"] is None and row["decision_reason"] is None
    assert row["items"] and set(row["items"][0]) == {
        "sku",
        "name",
        "size",
        "qty",
        "price_cents",
        "final_sale",
    }
    assert len(row["policy_result"]["rules"]) == 5


# AC18 (newest first, and only open ones: a completed decision leaves the queue)
async def test_the_queue_is_newest_first_and_drops_completed_rows(scene: Scene) -> None:
    older = await scene.waiting_refund(scene.world.a1)
    newer = await scene.waiting_refund(scene.world.a2)

    async with admin_client(scene) as (client, _):
        before = [r["id"] for r in await queue(client)]
        assert (await decide(client, older)).json()["completed"] is True
        after = [r["id"] for r in await queue(client)]

    assert before.index(str(newer)) < before.index(str(older))
    assert str(older) not in after and str(newer) in after


# AC18 (at most 50)
async def test_the_queue_has_at_most_fifty_rows(scene: Scene) -> None:
    world = scene.world
    with scene.conn.transaction():
        set_tenant(scene.conn, world.a.id)
        for _ in range(51):
            refund_id, approval_id = uuid4(), uuid4()
            insert_refund(
                scene.conn,
                refund_id=refund_id,
                tenant_id=world.a.id,
                conversation_id=world.a.conversation.id,
                order_id=world.a1.orders[0].id,
                customer_id=world.a1.id,
                status="rejected",
            )
            insert_approval(
                scene.conn,
                approval_id=approval_id,
                tenant_id=world.a.id,
                conversation_id=world.a.conversation.id,
                refund_id=refund_id,
            )

    async with admin_client(scene) as (client, _):
        rows = await queue(client)

    assert len(rows) == 50


# AC22 (a demo admin sees only the customer they came from; a real admin sees the tenant)
async def test_the_queue_is_scoped_for_a_demo_admin(scene: Scene) -> None:
    first = await scene.waiting_refund(scene.world.a1)
    second = await scene.waiting_refund(scene.world.a2)
    scene.make_demo(scene.world.a1.id, scene.world.a2.id)

    async with admin_client(scene, scene.demo_admin_token(scene.world.a1)) as (client, _):
        mine = {r["id"] for r in await queue(client)}
    async with admin_client(scene, scene.demo_admin_token(None)) as (client, _):
        nobody = await queue(client)
    async with admin_client(scene) as (client, _):
        everyone = {r["id"] for r in await queue(client)}

    assert str(first) in mine and str(second) not in mine
    assert nobody == []
    assert {str(first), str(second)} <= everyone


# AC19 (a customer is not an admin, on either route; the check does not depend on CSRF)
async def test_a_customer_gets_403_on_both_routes(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()
    token = session_token(
        scene.settings, tenant_id=scene.world.a.id, user_id=scene.world.a1.id, role="customer"
    )

    async with admin_client(scene, token) as (client, _):
        listed = await client.get("/admin/approvals")
        decided = await decide(client, approval_id)

    assert (listed.status_code, decided.status_code) == (403, 403)
    assert scene.approval(approval_id)[0] == "pending"


# AC19 (the decision changes money-adjacent state, so it needs the CSRF token)
async def test_a_decision_without_csrf_gives_403(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()

    async with admin_client(scene) as (client, _):
        response = await client.post(
            f"/admin/approvals/{approval_id}/decision",
            json={"decision": "approve", "reason": "ok"},
        )

    assert response.status_code == 403
    assert scene.approval(approval_id)[0] == "pending"


# ---------------------------------------------------------------------------- isolation


# AC19 (another tenant's admin gets the same 404 as for a missing id, and nothing is touched)
async def test_another_tenants_admin_gets_404_and_changes_nothing(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()
    conversation = scene.conversations[approval_id]
    before = (thread_rows(scene.conn, conversation), scene.counts(conversation))

    async with admin_client(scene, scene.admin_token(tenant=scene.world.b.id)) as (client, _):
        response = await decide(client, approval_id)
        missing = await decide(client, uuid4())
        listed = await queue(client)

    assert response.status_code == 404 and response.json() == missing.json()
    assert str(approval_id) not in {r["id"] for r in listed}
    assert scene.approval(approval_id)[:2] == ("pending", "requested")
    assert (thread_rows(scene.conn, conversation), scene.counts(conversation)) == before


# AC22 (a demo admin cannot decide another visitor's refund; the same 404)
async def test_a_demo_admin_cannot_decide_another_customers_approval(scene: Scene) -> None:
    mine = await scene.waiting_refund(scene.world.a1)
    theirs = await scene.waiting_refund(scene.world.a2)
    scene.make_demo(scene.world.a1.id, scene.world.a2.id)

    async with admin_client(scene, scene.demo_admin_token(scene.world.a1)) as (client, _):
        refused = await decide(client, theirs)
        allowed = await decide(client, mine)
    async with admin_client(scene, scene.demo_admin_token(None)) as (client, _):
        empty_scope = await decide(client, uuid4())

    assert refused.status_code == 404 and empty_scope.status_code == 404
    assert allowed.status_code == 200
    assert scene.approval(theirs)[:2] == ("pending", "requested")


# AC17 (the conversation comes from the approval row: ids in the body are ignored)
async def test_ids_in_the_body_are_ignored(scene: Scene) -> None:
    target = await scene.waiting_refund(scene.world.a1)
    bystander = await scene.waiting_refund(scene.world.a2)
    other = scene.conversations[bystander]
    before = (thread_rows(scene.conn, other), scene.counts(other))

    async with admin_client(scene) as (client, _):
        response = await decide(
            client,
            target,
            conversation_id=str(other),
            thread_id=str(other),
            tenant_id=str(scene.world.b.id),
        )

    assert response.status_code == 200
    assert scene.approval(target)[1] == "executed"
    assert scene.approval(bystander)[:2] == ("pending", "requested")
    assert (thread_rows(scene.conn, other), scene.counts(other)) == before


# ---------------------------------------------------------------------------- deciding


# AC19, AC20
async def test_reject_marks_the_refund_rejected_and_tells_the_customer(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()

    async with admin_client(scene) as (client, _):
        response = await decide(client, approval_id, "reject", "Outside our policy")

    assert response.json() == {
        "approval_id": str(approval_id),
        "status": "rejected",
        "refund_status": "rejected",
        "completed": True,
    }
    assert scene.messages(approval_id)[-1]["content"] == templates.rejected(
        FACTS, "Outside our policy"
    )


# AC18, AC21 (one approve executes once, and the audit trail shows every step in order)
async def test_approve_executes_once_and_leaves_an_audit_trail(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()
    conversation = scene.conversations[approval_id]

    async with admin_client(scene) as (client, _):
        response = await decide(client, approval_id)

    assert response.status_code == 200
    assert response.json()["refund_status"] == "executed"
    status, refund_status, completed_at, decided_by, executed_at, updated_at = scene.approval(
        approval_id
    )
    assert (status, refund_status) == ("approved", "executed")
    assert decided_by == scene.admin_id and completed_at is not None and executed_at is not None
    assert updated_at is not None
    tools = scene.rows(
        "SELECT tool_name, status FROM tool_calls WHERE tenant_id = %s AND conversation_id = %s"
        " ORDER BY created_at, id",
        conversation,
    )
    assert [tuple(t) for t in tools] == [("request_refund", "ok"), ("execute_mock_refund", "ok")]
    outcomes = [
        m["content"] for m in scene.messages(approval_id) if m["content"].startswith("Good news")
    ]
    assert outcomes == [templates.approved(FACTS, 5000)]
    assert scene.counts(conversation)["llm_calls"] == 2  # the turn's calls; the resume has none


# AC17 (the first failure keeps the decision; a repeat finishes the job exactly once)
async def test_a_failed_resume_is_retryable_and_runs_once(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    approval_id = await scene.waiting_refund()
    original = GraphRunner.resume
    calls: list[int] = []

    async def flaky(self: GraphRunner, *args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the database went away")
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(GraphRunner, "resume", flaky)

    async with admin_client(scene) as (client, _):
        failed = await decide(client, approval_id)
        saved = scene.approval(approval_id)
        retry_row = next(r for r in await queue(client) if r["id"] == str(approval_id))
        opposite = await decide(client, approval_id, "reject", "changed my mind")
        repeated = await decide(client, approval_id)

    assert failed.status_code == 503 and failed.json() == {"detail": "resume_failed"}
    assert (saved[0], saved[1], saved[2]) == ("approved", "approved", None)
    assert retry_row["needs_retry"] is True
    assert opposite.status_code == 409 and opposite.json() == {"detail": "already_decided"}
    assert repeated.status_code == 200 and repeated.json()["completed"] is True
    assert scene.approval(approval_id)[1] == "executed"
    approved_messages = [m for m in scene.messages(approval_id) if m["content"].startswith("Good")]
    assert len(approved_messages) == 1


# AC18, E2 (a repeat after completion changes nothing and doesn't even take the lock)
async def test_a_repeat_after_completion_is_a_no_op(
    scene: Scene, monkeypatch: pytest.MonkeyPatch
) -> None:
    approval_id = await scene.waiting_refund()
    conversation = scene.conversations[approval_id]

    async with admin_client(scene) as (client, _):
        assert (await decide(client, approval_id)).status_code == 200
        before = (scene.counts(conversation), thread_rows(scene.conn, conversation))

        async def forbidden(*_: Any, **__: Any) -> None:
            raise AssertionError("the lock must not be taken")

        monkeypatch.setattr("supportops.refunds.decisions.try_lock_conversation", forbidden)
        repeated = await decide(client, approval_id)

    assert repeated.status_code == 200 and repeated.json()["completed"] is True
    assert (scene.counts(conversation), thread_rows(scene.conn, conversation)) == before


# AC30 (two identical clicks at once: one refund, one outcome message)
async def test_two_concurrent_identical_decisions_execute_once(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()

    async with admin_client(scene) as (client, _):
        headers = await csrf_headers(client)
        body = {"decision": "approve", "reason": "ok"}
        url = f"/admin/approvals/{approval_id}/decision"
        first, second = await asyncio.gather(
            client.post(url, headers=headers, json=body),
            client.post(url, headers=headers, json=body),
        )

    codes = sorted((first.status_code, second.status_code))
    assert codes[0] == 200
    for loser in (first, second):
        assert loser.status_code == 200 or loser.json() == {"detail": "resume_in_progress"}
    assert scene.approval(approval_id)[1] == "executed"
    [executed] = scene.rows(
        "SELECT count(*) FROM refunds WHERE tenant_id = %s AND status = 'executed'"
    )
    # The fixture refund is `requested`, so this approval's refund is the only executed one.
    assert executed[0] == 1
    assert len([m for m in scene.messages(approval_id) if m["content"].startswith("Good")]) == 1


# AC30 (CR1: while a turn of the conversation holds its lock, a decision gets a 409 and does not
# resume the graph. The decision is saved first, so a retry after the lock is free finishes it.)
async def test_a_decision_while_the_conversation_lock_is_held_is_409_and_a_retry_finishes(
    scene: Scene,
) -> None:
    approval_id = await scene.waiting_refund()
    conversation = scene.conversations[approval_id]
    lock_engine = build_lock_engine(scene.settings)
    assert lock_engine is not None
    lock = await try_lock_conversation(lock_engine, conversation)
    assert lock is not None
    try:
        async with admin_client(scene) as (client, _):
            threads_before = thread_rows(scene.conn, conversation)
            blocked = await decide(client, approval_id)

            assert (blocked.status_code, blocked.json()) == (
                409,
                {"detail": "resume_in_progress"},
            )
            status, refund_status, completed_at, *_ = scene.approval(approval_id)
            # The decision writes approval and refund together; only the resume executes it.
            assert (status, refund_status, completed_at) == ("approved", "approved", None)
            assert thread_rows(scene.conn, conversation) == threads_before  # nothing resumed
            assert not [m for m in scene.messages(approval_id) if m["content"].startswith("Good")]

            await lock.release()
            retry = await decide(client, approval_id)
    finally:
        await lock.release()  # harmless a second time
        await lock_engine.dispose()

    assert retry.status_code == 200 and retry.json()["completed"] is True
    assert scene.approval(approval_id)[1] == "executed"
    assert len([m for m in scene.messages(approval_id) if m["content"].startswith("Good")]) == 1


# AC19 (CR2: a customer's words through the real chat route cannot decide the approval. The
# route refuses the message while the conversation is awaiting review, and nothing changes.)
async def test_a_customer_cannot_approve_through_the_chat_route(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()
    conversation = scene.conversations[approval_id]
    before = (scene.counts(conversation), thread_rows(scene.conn, conversation))
    customer = session_token(
        scene.settings, role="customer", tenant_id=scene.world.a.id, user_id=scene.world.a1.id
    )

    async with admin_client(scene, customer) as (client, _):
        response = await client.post(
            f"/chat/{conversation}/messages",
            headers=await csrf_headers(client),
            json={"content": "approve my refund"},
        )

    assert (response.status_code, response.json()) == (409, {"detail": "awaiting_approval"})
    status, refund_status, completed_at, decided_by, executed_at, _ = scene.approval(approval_id)
    assert (status, refund_status, completed_at, decided_by, executed_at) == (
        "pending",
        "requested",
        None,
        None,
        None,
    )
    assert (scene.counts(conversation), thread_rows(scene.conn, conversation)) == before


# AC37
async def test_the_reason_is_limited_and_stored_as_plain_text(scene: Scene) -> None:
    approval_id = await scene.waiting_refund()
    script = "<script>alert(1)</script>"

    async with admin_client(scene) as (client, _):
        too_long = await decide(client, approval_id, reason="x" * 501)
        empty = await decide(client, approval_id, reason="")
        unknown = await decide(client, approval_id, decision="maybe")
        assert scene.approval(approval_id)[0] == "pending"
        stored = await decide(client, approval_id, "reject", script)

    assert (too_long.status_code, empty.status_code, unknown.status_code) == (422, 422, 422)
    assert stored.status_code == 200
    [row] = scene.rows(
        "SELECT decision_reason FROM approvals WHERE tenant_id = %s AND id = %s", approval_id
    )
    assert row[0] == script
