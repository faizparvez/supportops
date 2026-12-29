"""The admin activity log: GET /admin/activity over the tool_calls table.

Tenant isolation, the demo admin's per-customer scope, roles, and what a row may contain.
Only real routes, a real database and the app role: nothing is faked.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import FastAPI
from psycopg.types.json import Jsonb

from support.api import api_client, insert_admin, session_token, use_session
from support.tenants import (
    SeededUser,
    TwoTenants,
    insert_conversation,
    insert_tool_call,
    set_tenant,
)
from supportops.auth.tokens import create_session_token
from supportops.config import Settings
from supportops.db.models import User
from supportops.main import create_app

pytestmark = pytest.mark.integration

ROW_FIELDS = {
    "id",
    "created_at",
    "tool_name",
    "status",
    "result_summary",
    "latency_ms",
    "order_number",
}
PRIVATE_REASON = "a private reason the customer typed"


class Scene:
    """Two tenants, a real admin in each, and extra tool calls with varied arguments."""

    def __init__(self, conn: psycopg.Connection, world: TwoTenants, settings: Settings) -> None:
        self.conn, self.world, self.settings = conn, world, settings
        self.admin_a = insert_admin(conn, world.a.id, email="admin@a.example")
        self.admin_b = insert_admin(conn, world.b.id, email="admin@b.example")

    def add_call(
        self,
        customer: SeededUser,
        *,
        args: dict[str, Any],
        tenant: UUID | None = None,
        at: datetime | None = None,
        tool_name: str = "request_refund",
        status: str = "ok",
        summary: str = "checked",
    ) -> UUID:
        """A tool call in a new conversation of this customer; returns the tool call's id."""
        tenant = tenant or self.world.a.id
        conversation_id, call_id = uuid4(), uuid4()
        with self.conn.transaction():
            set_tenant(self.conn, tenant)
            insert_conversation(
                self.conn,
                conversation_id=conversation_id,
                tenant_id=tenant,
                customer_id=customer.id,
            )
            insert_tool_call(
                self.conn, tool_call_id=call_id, tenant_id=tenant, conversation_id=conversation_id
            )
            self.conn.execute(
                "UPDATE tool_calls SET args = %s, tool_name = %s, status = %s,"
                " result_summary = %s, created_at = %s WHERE id = %s",
                (Jsonb(args), tool_name, status, summary, at or datetime.now(UTC), call_id),
            )
        return call_id

    def admin_token(self, tenant: UUID | None = None) -> str:
        tenant = tenant or self.world.a.id
        user = self.admin_b if tenant == self.world.b.id else self.admin_a
        return session_token(self.settings, role="admin", tenant_id=tenant, user_id=user)

    def make_demo(self, *users: UUID) -> None:
        with self.conn.transaction():
            set_tenant(self.conn, self.world.a.id)
            for user in users:
                self.conn.execute(
                    "UPDATE users SET is_demo = true, expires_at = %s WHERE id = %s",
                    (datetime.now(UTC) + timedelta(hours=12), user),
                )

    def demo_admin_token(self, customer: SeededUser | None) -> str:
        """The shared demo admin's session, scoped to one customer or to nobody."""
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
def scene(owner_conn: psycopg.Connection, two_tenants: TwoTenants, api_settings: Settings) -> Scene:
    return Scene(owner_conn, two_tenants, api_settings)


async def get_activity(scene: Scene, token: str | None) -> tuple[int, Any, str]:
    """Call the route as this session (None: signed out). Returns status, JSON and raw text."""
    app: FastAPI = create_app(scene.settings)
    try:
        async with api_client(app) as client:
            if token is not None:
                use_session(client, token)
            response = await client.get("/admin/activity")
        body = response.json() if response.status_code == 200 else None
        return response.status_code, body, response.text
    finally:
        await app.state.database.engine.dispose()


def ids_of(rows: list[dict[str, Any]]) -> set[str]:
    return {row["id"] for row in rows}


# Tenant isolation: the whole point of the feature.
async def test_a_tenant_admin_sees_only_their_own_tenants_calls(scene: Scene) -> None:
    world = scene.world
    mine = scene.add_call(world.a1, args={"order_number": "VO-10001"})
    theirs = scene.add_call(world.b1, args={"order_number": "VO-10001"}, tenant=world.b.id)

    status_a, rows_a, _ = await get_activity(scene, scene.admin_token())
    status_b, rows_b, _ = await get_activity(scene, scene.admin_token(world.b.id))

    assert (status_a, status_b) == (200, 200)
    assert str(mine) in ids_of(rows_a) and str(theirs) not in ids_of(rows_a)
    assert ids_of(rows_a) == {str(world.a.conversation.tool_call_id), str(mine)}
    assert str(theirs) in ids_of(rows_b) and str(mine) not in ids_of(rows_b)
    assert str(world.a.conversation.tool_call_id) not in ids_of(rows_b)


# The shared demo admin sees only the customer they came from, not the tenant's others.
async def test_a_demo_admin_sees_only_their_customers_calls(scene: Scene) -> None:
    world = scene.world
    first = scene.add_call(world.a1, args={"order_number": "VO-10001"})
    second = scene.add_call(world.a2, args={"order_number": "VO-10002"})
    scene.make_demo(world.a1.id, world.a2.id)

    status, rows, _ = await get_activity(scene, scene.demo_admin_token(world.a1))
    _, everyone, _ = await get_activity(scene, scene.admin_token())

    assert status == 200
    assert str(first) in ids_of(rows) and str(second) not in ids_of(rows)
    # a1's seeded conversation has a call too; a2's call and tenant B's are absent
    assert ids_of(rows) == {str(first), str(world.a.conversation.tool_call_id)}
    assert {str(first), str(second)} <= ids_of(everyone)


# Scope "none": a demo admin with no customer session has nothing to look at.
async def test_a_demo_admin_with_no_customer_gets_an_empty_list(scene: Scene) -> None:
    scene.add_call(scene.world.a1, args={"order_number": "VO-10001"})

    status, rows, _ = await get_activity(scene, scene.demo_admin_token(None))

    assert (status, rows) == (200, [])


async def test_a_customer_gets_403(scene: Scene) -> None:
    token = session_token(
        scene.settings,
        tenant_id=scene.world.a.id,
        user_id=scene.world.a1.id,
        role="customer",
    )

    status, _, _ = await get_activity(scene, token)

    assert status == 403


async def test_signed_out_gets_401(scene: Scene) -> None:
    status, _, _ = await get_activity(scene, None)

    assert status == 401


# Rows carry the order number and nothing else from the arguments.
async def test_rows_expose_the_order_number_and_no_other_argument(scene: Scene) -> None:
    world = scene.world
    scene.add_call(
        world.a1,
        args={
            "order_number": "VO-10001",
            "reason": PRIVATE_REASON,
            "note": "x",
            "customer_id": "c",
        },
    )
    scene.add_call(world.a1, args={"order_number": 10001, "reason": PRIVATE_REASON})
    scene.add_call(world.a1, args={"reason": PRIVATE_REASON})

    _, rows, text = await get_activity(scene, scene.admin_token())

    assert all(set(row) == ROW_FIELDS for row in rows)
    assert PRIVATE_REASON not in text and "customer_id" not in text and "args" not in text
    numbers = [row["order_number"] for row in rows]
    assert numbers.count("VO-10001") == 2  # the seeded call and the first added one
    assert numbers.count(None) == 2  # a number that is not a string, and a missing one


# Newest first, at most 50.
async def test_the_log_is_newest_first_and_limited_to_50(scene: Scene) -> None:
    base = datetime.now(UTC) - timedelta(hours=1)
    for minute in range(55):
        scene.add_call(
            scene.world.a1, args={"order_number": "VO-10001"}, at=base + timedelta(minutes=minute)
        )

    _, rows, _ = await get_activity(scene, scene.admin_token())

    assert len(rows) == 50
    times = [row["created_at"] for row in rows]
    assert times == sorted(times, reverse=True)


async def test_row_values_come_from_the_tool_call(scene: Scene) -> None:
    call = scene.add_call(
        scene.world.a1,
        args={"order_number": "VO-10002"},
        tool_name="execute_mock_refund",
        status="refused",
        summary="refused: not approved",
    )

    _, rows, _ = await get_activity(scene, scene.admin_token())

    [row] = [r for r in rows if r["id"] == str(call)]
    assert (row["tool_name"], row["status"], row["result_summary"]) == (
        "execute_mock_refund",
        "refused",
        "refused: not approved",
    )
    assert (row["order_number"], row["latency_ms"]) == ("VO-10002", 12)
