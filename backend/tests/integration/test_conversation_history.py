"""Reading a conversation back: the list, the full history, and the poll limit
(spec 06, R2, R14, R34, AC3, AC4, AC39).

The SPA reloads and polls these routes, so they must show a customer only their own
conversations, and polling must never use up the allowance for sending messages.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr

from support.api import api_client, insert_admin, session_token, use_session
from support.chat import NOW, TENANT_SETTINGS, add_chat_chunks, chat_services, chat_settings
from support.graph import thread_rows
from support.llms import ScriptedChatModel
from support.tenants import SeededUser, TwoTenants, set_tenant
from supportops.config import Settings

pytestmark = pytest.mark.integration

NOT_FOUND = {"detail": "Not found"}

# One fixed clock for the step tests: rows inserted by separate transactions must not drift.
TIMELINE_START = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def world(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> TwoTenants:
    add_chat_chunks(owner_conn, two_tenants)
    with owner_conn.transaction():
        set_tenant(owner_conn, two_tenants.a.id)
        owner_conn.execute(
            "UPDATE tenants SET settings = settings || %s::jsonb WHERE id = %s",
            (json.dumps(TENANT_SETTINGS), two_tenants.a.id),
        )
    return two_tenants


def history_settings(app_database_url: SecretStr, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_database_url": app_database_url,
        "chat_messages_per_ip_per_hour": 1000,
        "chat_messages_per_ip_per_day": 1000,
    }
    values.update(overrides)
    return chat_settings(**values)


@asynccontextmanager
async def history_app(settings: Settings) -> AsyncIterator[FastAPI]:
    """A fresh app and engine each time: a second one proves the data came from the database."""
    from supportops.main import create_app

    services = chat_services(settings, [ScriptedChatModel()])
    app = create_app(settings, chat_services=services, clock=lambda: NOW)
    try:
        yield app
    finally:
        await app.state.database.engine.dispose()


@asynccontextmanager
async def as_user(
    app: FastAPI, settings: Settings, tenant_id: UUID, user_id: UUID, *, role: str = "customer"
) -> AsyncIterator[AsyncClient]:
    async with api_client(app) as client:
        use_session(
            client, session_token(settings, tenant_id=tenant_id, user_id=user_id, role=role)
        )
        yield client


def add_conversation(
    conn: psycopg.Connection,
    tenant_id: UUID,
    customer: SeededUser,
    *,
    status: str = "active",
    updated_minutes_ago: int = 0,
    messages: tuple[tuple[str, str], ...] = (),
) -> UUID:
    """A conversation with messages, inserted as the owner, so ordering and status are exact."""
    conversation_id = uuid4()
    with conn.transaction():
        set_tenant(conn, tenant_id)
        conn.execute(
            "INSERT INTO conversations (id, tenant_id, customer_id, status, updated_at)"
            " VALUES (%s, %s, %s, %s, now() - make_interval(mins => %s))",
            (conversation_id, tenant_id, customer.id, status, updated_minutes_ago),
        )
        for offset, (role, content) in enumerate(messages):
            conn.execute(
                "INSERT INTO messages (id, tenant_id, conversation_id, role, content, created_at)"
                " VALUES (%s, %s, %s, %s, %s, now() - make_interval(secs => %s))",
                (uuid4(), tenant_id, conversation_id, role, content, 100 - offset),
            )
    return conversation_id


def poll_counters(conn: psycopg.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT scope, count FROM rate_counters ORDER BY scope").fetchall()
    return {scope: count for scope, count in rows}


# AC3 (R14): the list shows only the caller's conversations, most recently used first
async def test_the_list_shows_only_the_callers_conversations_newest_first(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    older = add_conversation(owner_conn, world.a.id, world.a1, updated_minutes_ago=30)
    newer = add_conversation(owner_conn, world.a.id, world.a1, updated_minutes_ago=5)
    add_conversation(owner_conn, world.a.id, world.a2)  # another customer, same tenant
    add_conversation(owner_conn, world.b.id, world.b1)  # another tenant
    settings = history_settings(app_database_url)

    async with history_app(settings) as app, as_user(app, settings, world.a.id, world.a1.id) as c:
        response = await c.get("/conversations")

    assert response.status_code == 200
    ids = [item["id"] for item in response.json()]
    # The fixture's own conversation (updated "now") is the newest; the two added follow it.
    assert ids == [str(world.a.conversation.id), str(newer), str(older)]
    assert set(response.json()[0]) == {"id", "status", "created_at", "updated_at"}


# R14, AC4: the history comes from the database, with the status, after a restart
async def test_an_owner_reads_the_saved_messages_and_status_after_a_restart(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    conversation = add_conversation(
        owner_conn,
        world.a.id,
        world.a1,
        status="escalated",
        messages=(("user", "Where is my order?"), ("assistant", "It shipped yesterday.")),
    )
    settings = history_settings(app_database_url)

    async with (
        history_app(settings) as first,
        as_user(first, settings, world.a.id, world.a1.id) as c,
    ):
        before = await c.get(f"/conversations/{conversation}")
    # A second app has a second engine: whatever it returns came from the database.
    async with (
        history_app(settings) as second,
        as_user(second, settings, world.a.id, world.a1.id) as c,
    ):
        after = await c.get(f"/conversations/{conversation}")

    assert before.status_code == after.status_code == 200
    body = after.json()
    assert body == before.json()
    assert body["status"] == "escalated"
    assert body["starter_questions"] == TENANT_SETTINGS["starter_questions"]
    assert [(m["role"], m["content"]) for m in body["messages"]] == [
        ("user", "Where is my order?"),
        ("assistant", "It shipped yesterday."),
    ]
    assert set(body["messages"][0]) == {"id", "role", "content", "citations", "created_at", "steps"}


# AC3: not mine, not my tenant's and not there look the same, and nothing else moves
async def test_another_customers_tenants_and_missing_conversations_are_the_same_404(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    mine = add_conversation(owner_conn, world.a.id, world.a1)
    theirs = add_conversation(owner_conn, world.a.id, world.a2)
    other_tenant = add_conversation(owner_conn, world.b.id, world.b1)
    settings = history_settings(app_database_url)
    before = [thread_rows(owner_conn, c) for c in (mine, theirs, other_tenant)]

    async with history_app(settings) as app, as_user(app, settings, world.a.id, world.a1.id) as c:
        answers = [await c.get(f"/conversations/{i}") for i in (theirs, other_tenant, uuid4())]
        own = await c.get(f"/conversations/{mine}")

    assert [(r.status_code, r.json()) for r in answers] == [(404, NOT_FOUND)] * 3
    assert own.status_code == 200
    assert [thread_rows(owner_conn, c) for c in (mine, theirs, other_tenant)] == before


def add_tool_call(
    conn: psycopg.Connection,
    tenant_id: UUID,
    conversation_id: UUID,
    tool_name: str,
    status: str,
    *,
    seconds_ago: float,
) -> None:
    """A tool_calls row with secrets in the fields the customer must never see."""
    with conn.transaction():
        set_tenant(conn, tenant_id)
        conn.execute(
            "INSERT INTO tool_calls (id, tenant_id, conversation_id, tool_name, args,"
            " result_summary, status, latency_ms, created_at)"
            " VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, 4242, %s)",
            (
                uuid4(),
                tenant_id,
                conversation_id,
                tool_name,
                json.dumps({"order_number": "VO-ARGS-SECRET"}),
                "RESULT-SUMMARY-SECRET",
                status,
                TIMELINE_START + timedelta(seconds=-seconds_ago),
            ),
        )


def add_message_at(
    conn: psycopg.Connection,
    tenant_id: UUID,
    conversation_id: UUID,
    role: str,
    content: str,
    *,
    seconds_ago: float,
) -> None:
    with conn.transaction():
        set_tenant(conn, tenant_id)
        conn.execute(
            "INSERT INTO messages (id, tenant_id, conversation_id, role, content, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (
                uuid4(),
                tenant_id,
                conversation_id,
                role,
                content,
                TIMELINE_START + timedelta(seconds=-seconds_ago),
            ),
        )


# Steps: each tool call goes to the first assistant message at or after it
async def test_each_tool_call_is_a_step_of_the_assistant_message_that_followed_it(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    conversation = add_conversation(owner_conn, world.a.id, world.a1)
    tenant = world.a.id
    timeline: list[tuple[str, str, float]] = [
        ("user", "Where is VO-10001?", 100),
        ("assistant", "It shipped.", 98),
        ("user", "Refund it please", 90),
        ("assistant", "Waiting for review.", 88),
        ("assistant", "Approved and done.", 49),
    ]
    for role, content, ago in timeline:
        add_message_at(owner_conn, tenant, conversation, role, content, seconds_ago=ago)
    calls = [
        ("lookup_order", "ok", 99),
        ("lookup_order", "ok", 98.5),
        ("request_refund", "refused", 89),
        ("execute_mock_refund", "ok", 50),
        ("create_ticket", "ok", 10),  # after every message: belongs to none
    ]
    for name, status, ago in calls:
        add_tool_call(owner_conn, tenant, conversation, name, status, seconds_ago=ago)
    settings = history_settings(app_database_url)

    async with history_app(settings) as app, as_user(app, settings, tenant, world.a1.id) as c:
        response = await c.get(f"/conversations/{conversation}")

    assert response.status_code == 200
    messages = response.json()["messages"]
    assert [m["steps"] for m in messages] == [
        [],  # a user message never has steps
        [
            {"name": "lookup_order", "status": "ok"},
            {"name": "lookup_order", "status": "ok"},
        ],
        [],
        [{"name": "request_refund", "status": "refused"}],
        [{"name": "execute_mock_refund", "status": "ok"}],
    ]
    assert all(set(step) == {"name", "status"} for m in messages for step in m["steps"])


# Steps: nothing but the name and the outcome leaves the server
async def test_the_response_never_carries_a_tool_calls_args_summary_or_latency(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    conversation = add_conversation(owner_conn, world.a.id, world.a1)
    add_message_at(owner_conn, world.a.id, conversation, "user", "Hi", seconds_ago=30)
    add_tool_call(owner_conn, world.a.id, conversation, "lookup_order", "ok", seconds_ago=29)
    add_message_at(owner_conn, world.a.id, conversation, "assistant", "Hello", seconds_ago=28)
    settings = history_settings(app_database_url)

    async with history_app(settings) as app, as_user(app, settings, world.a.id, world.a1.id) as c:
        response = await c.get(f"/conversations/{conversation}")

    for secret in ("VO-ARGS-SECRET", "RESULT-SUMMARY-SECRET", "latency", "args"):
        assert secret not in response.text


# Steps: another customer's tool calls are as invisible as their messages
async def test_another_customers_conversation_with_steps_is_still_404(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    theirs = add_conversation(owner_conn, world.a.id, world.a2)
    add_message_at(owner_conn, world.a.id, theirs, "assistant", "Hi", seconds_ago=10)
    add_tool_call(owner_conn, world.a.id, theirs, "lookup_order", "ok", seconds_ago=11)
    settings = history_settings(app_database_url)

    async with history_app(settings) as app, as_user(app, settings, world.a.id, world.a1.id) as c:
        response = await c.get(f"/conversations/{theirs}")

    assert (response.status_code, response.json()) == (404, NOT_FOUND)


# R14: an admin, demo or not, is not a customer and may not read a customer's chat
@pytest.mark.parametrize("is_demo", [False, True])
async def test_an_admin_gets_403_on_both_routes(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants, is_demo: bool
) -> None:
    admin_id = insert_admin(owner_conn, world.a.id)
    if is_demo:
        with owner_conn.transaction():
            set_tenant(owner_conn, world.a.id)
            owner_conn.execute("UPDATE users SET is_demo = true WHERE id = %s", (admin_id,))
    settings = history_settings(app_database_url)

    async with (
        history_app(settings) as app,
        as_user(app, settings, world.a.id, admin_id, role="admin") as c,
    ):
        listing = await c.get("/conversations")
        one = await c.get(f"/conversations/{world.a.conversation.id}")

    assert (listing.status_code, one.status_code) == (403, 403)


# AC39: polling has its own allowance and never touches the chat counters
async def test_polling_does_not_use_the_chat_allowance(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    owner_conn.execute("DELETE FROM rate_counters")
    settings = history_settings(app_database_url, conversation_polls_per_ip_per_minute=1000)

    async with history_app(settings) as app, as_user(app, settings, world.a.id, world.a1.id) as c:
        codes = {
            (await c.get(f"/conversations/{world.a.conversation.id}")).status_code
            for _ in range(100)
        }

    assert codes == {200}
    counters = poll_counters(owner_conn)
    assert "chat_ip_hour" not in counters and "chat_ip_day" not in counters
    assert counters == {"conversation_poll_ip_minute": 100}


# AC39
async def test_the_sixty_first_poll_in_a_minute_is_429_with_retry_after(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    owner_conn.execute("DELETE FROM rate_counters")
    settings = history_settings(app_database_url)  # the default: 60 polls a minute

    async with history_app(settings) as app, as_user(app, settings, world.a.id, world.a1.id) as c:
        codes = [(await c.get(f"/conversations/{world.a.conversation.id}")).status_code]
        codes += [(await c.get(f"/conversations/{world.a.conversation.id}")).status_code]
        for _ in range(58):
            await c.get(f"/conversations/{world.a.conversation.id}")
        refused = await c.get(f"/conversations/{world.a.conversation.id}")

    assert codes == [200, 200]
    assert refused.status_code == 429
    assert int(refused.headers["Retry-After"]) >= 1
    assert poll_counters(owner_conn) == {"conversation_poll_ip_minute": 60}
