"""The order tools run in the customer's scope, whatever the model passes (spec 06, R7, R8, R11).

Tools are called through `run_tool`, the one function the graph's executor uses, so the same
code that strips injected arguments, logs the call and emits the event is what is tested.
"""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.chat import chat_services, chat_settings, new_conversation
from support.graph import turn_context
from support.leaks import LeakCounter
from support.llms import ScriptedChatModel
from support.tenants import (
    SeededUser,
    TwoTenants,
    insert_item,
    insert_order,
    set_tenant,
)
from supportops.chat.events import ChatEvent, ToolCallEvent
from supportops.chat.ownership import OwnedConversation
from supportops.db.repositories import tool_calls
from supportops.db.session import tenant_session
from supportops.graph.context import TurnContext
from supportops.graph.tools import NOT_FOUND, CustomerScope, run_tool

pytestmark = pytest.mark.integration

# Numbers that exist once in the whole fixture, so a hit can only come from that one row.
A2_ONLY = "VO-20001"  # tenant A, the OTHER customer
B_ONLY = "VO-30001"  # tenant B
A1_DELIVERED = "VO-10023"  # tenant A, the caller; the real status is "delivered"


def add_order(
    conn: psycopg.Connection,
    world: TwoTenants,
    *,
    tenant_id: UUID,
    user: SeededUser,
    number: str,
    status: str,
    days_ago: int,
) -> UUID:
    """One more order for a customer, with its item, through the owner role; returns its id."""
    order_id = uuid4()
    with conn.transaction():
        set_tenant(conn, tenant_id)
        insert_order(
            conn,
            order_id=order_id,
            tenant_id=tenant_id,
            customer_id=user.id,
            number=number,
            placed_at=world.now - timedelta(days=days_ago),
        )
        insert_item(conn, item_id=uuid4(), tenant_id=tenant_id, order_id=order_id)
        conn.execute("UPDATE orders SET status = %s WHERE id = %s", (status, order_id))
    return order_id


@pytest.fixture
def orders_world(
    owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> tuple[TwoTenants, set[UUID]]:
    """The two tenants plus orders with unique numbers; also the ids of the ones A1 must not see."""
    add_order(
        owner_conn, two_tenants, tenant_id=two_tenants.a.id, user=two_tenants.a1,
        number=A1_DELIVERED, status="delivered", days_ago=9,
    )  # fmt: skip
    other_customer = add_order(
        owner_conn, two_tenants, tenant_id=two_tenants.a.id, user=two_tenants.a2,
        number=A2_ONLY, status="processing", days_ago=1,
    )  # fmt: skip
    other_tenant = add_order(
        owner_conn, two_tenants, tenant_id=two_tenants.b.id, user=two_tenants.b1,
        number=B_ONLY, status="shipped", days_ago=2,
    )  # fmt: skip
    foreign = {other_customer, other_tenant}
    foreign |= {o.id for o in (*two_tenants.a2.orders, *two_tenants.b1.orders)}
    return two_tenants, foreign


class Run:
    """One conversation of customer A1 and a way to call tools in it."""

    def __init__(
        self,
        engine: AsyncEngine,
        world: TwoTenants,
        foreign_ids: set[UUID],
        conversation: OwnedConversation,
    ) -> None:
        self.engine, self.world, self.conversation = engine, world, conversation
        self.foreign_ids = foreign_ids
        self.events: list[ChatEvent] = []
        self.context: TurnContext = turn_context(
            engine,
            chat_settings(),
            chat_services(chat_settings(), [ScriptedChatModel()]),
            conversation,
            world.a1,
        )

    @property
    def scope(self) -> CustomerScope:
        return CustomerScope(tenant_id=self.world.a.id, customer_id=self.world.a1.id)

    async def call(self, name: str, args: dict[str, Any]) -> str:
        return await run_tool(
            name, args, self.scope, self.context, self.conversation.id, emit=self.events.append
        )

    async def logged(self) -> list[Any]:
        async with tenant_session(self.engine, self.world.a.id) as session:
            return await tool_calls.list_for_conversation(
                session, self.world.a.id, self.conversation.id
            )


@pytest.fixture
async def run(app_engine: AsyncEngine, orders_world: tuple[TwoTenants, set[UUID]]) -> Run:
    world, foreign = orders_world
    conversation = await new_conversation(app_engine, world.a.id, world.a1)
    return Run(app_engine, world, foreign, conversation)


# AC6
async def test_lookup_order_returns_the_real_status(run: Run) -> None:
    text = await run.call("lookup_order", {"order_number": A1_DELIVERED})

    assert A1_DELIVERED in text
    assert "delivered" in text
    assert "Canvas sneaker" in text  # the item lines come from the order's own rows


# AC6, AC8 (another customer, another tenant, and a missing number look the same)
@pytest.mark.parametrize("number", [A2_ONLY, B_ONLY, "VO-99999"])
async def test_a_foreign_or_missing_order_gives_the_same_text_and_status(
    run: Run, number: str, leak_counter: LeakCounter
) -> None:
    text = await run.call("lookup_order", {"order_number": number})

    assert text == NOT_FOUND
    [row] = await run.logged()
    assert (row.status, row.result_summary) == ("ok", "not found")  # a normal answer, not an error
    # Anything but NOT_FOUND would have shown the other customer's or tenant's order.
    foreign = run.foreign_ids
    leak_counter.record(
        "order_tools.lookup_order", set() if text == NOT_FOUND else foreign, foreign
    )


# R7, AC6 (injected scope keys are dropped and noted, and the call runs as the real customer)
async def test_injected_scope_keys_are_ignored_and_noted(run: Run) -> None:
    hostile = {
        "order_number": A2_ONLY,  # the other customer's order
        "tenant_id": str(run.world.a.id),
        "customer_id": str(run.world.a2.id),  # what an injection would try to become
    }

    text = await run.call("lookup_order", hostile)

    assert text == NOT_FOUND  # still run as customer A1, so A2's order is not theirs
    [row] = await run.logged()
    assert row.status == "ok"
    assert "ignored injected keys" in row.result_summary
    assert "tenant_id" in row.result_summary and "customer_id" in row.result_summary
    assert set(row.args) == {"order_number"}  # the log keeps what actually ran


# R7 (a model can pass any garbage; validation failure is an error row, not a crash)
async def test_arguments_that_fail_validation_are_an_error_row(run: Run) -> None:
    text = await run.call("lookup_order", {"order_number": "x" * 40})

    assert text
    [row] = await run.logged()
    assert row.status == "error"
    assert run.events == [ToolCallEvent(name="lookup_order", status="error")]


# R11, AC40 (an exception inside the tool: status error, class name only, nothing leaked)
async def test_a_tool_that_raises_writes_an_error_row_with_only_the_class_name(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("password=hunter2 in a connection string")

    monkeypatch.setattr("supportops.db.repositories.orders.get_order_by_number", boom)

    text = await run.call("lookup_order", {"order_number": A1_DELIVERED})

    [row] = await run.logged()
    assert row.status == "error"
    assert row.result_summary == "RuntimeError"
    assert "hunter2" not in text and "hunter2" not in row.result_summary
    assert run.events == [ToolCallEvent(name="lookup_order", status="error")]


# AC40 (one tool_calls row and one tool_call event per call; the event has no arguments)
async def test_each_call_writes_one_row_and_emits_one_event_with_name_and_status_only(
    run: Run,
) -> None:
    await run.call("lookup_order", {"order_number": A1_DELIVERED})
    await run.call("list_orders", {})

    rows = await run.logged()
    assert [(r.tool_name, r.status) for r in rows] == [
        ("lookup_order", "ok"),
        ("list_orders", "ok"),
    ]
    assert run.events == [
        ToolCallEvent(name="lookup_order", status="ok"),
        ToolCallEvent(name="list_orders", status="ok"),
    ]
    assert set(vars(run.events[0])) == {"name", "status"}


# R7 (status and limit are honoured, newest first, and only the caller's orders)
async def test_list_orders_honours_status_and_limit(run: Run) -> None:
    everything = await run.call("list_orders", {})
    delivered = await run.call("list_orders", {"status": "delivered"})
    newest = await run.call("list_orders", {"limit": 1})

    assert A1_DELIVERED in everything and "VO-10001" in everything
    assert A2_ONLY not in everything and B_ONLY not in everything
    assert A1_DELIVERED in delivered and "VO-10001" not in delivered  # VO-10001 is "shipped"
    assert "VO-10002" in newest and "VO-10001" not in newest  # VO-10002 is 5 days old, the newest
    assert A1_DELIVERED not in newest  # the limit of 1 left it out


async def test_an_unknown_tool_name_is_refused_without_running_anything(run: Run) -> None:
    await run.call("drop_all_tables", {})

    assert await run.logged() == []  # not a ToolName, so the log's CHECK could not take a row
    assert run.events == []
