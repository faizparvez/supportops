"""One turn at a time per conversation (spec 06, R23, R26; AC16, AC30 customer parts).

The lock is a Postgres session advisory lock on its own `NullPool` connection. These tests use
the real database and the real routes with fake models.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, session_token, use_session
from support.chat import (
    NOW,
    TENANT_SETTINGS,
    add_chat_chunks,
    chat_services,
    chat_settings,
    messages_of,
)
from support.llms import ScriptedChatModel
from support.sse import names, parse_sse
from support.tenants import TwoTenants, insert_conversation, set_tenant
from supportops.chat import lock as lock_module
from supportops.chat.lock import build_lock_engine, try_lock_conversation
from supportops.config import Settings

pytestmark = pytest.mark.integration

QUESTION = "How long do I have to return an item?"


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


def settings_for(app_database_url: SecretStr, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_database_url": app_database_url,
        "chat_messages_per_ip_per_hour": 1000,
        "chat_messages_per_ip_per_day": 1000,
    }
    values.update(overrides)
    return chat_settings(**values)


@asynccontextmanager
async def chat_app(settings: Settings, model: ScriptedChatModel) -> AsyncIterator[FastAPI]:
    from supportops.main import create_app

    app = create_app(settings, chat_services=chat_services(settings, [model]), clock=lambda: NOW)
    try:
        yield app
    finally:
        await app.state.database.engine.dispose()


@asynccontextmanager
async def customer(
    app: FastAPI, settings: Settings, world: TwoTenants
) -> AsyncIterator[AsyncClient]:
    async with api_client(app) as client:
        use_session(client, session_token(settings, tenant_id=world.a.id, user_id=world.a1.id))
        yield client


async def send(client: AsyncClient, conversation_id: UUID, headers: dict[str, str]) -> Response:
    return await client.post(
        f"/chat/{conversation_id}/messages", headers=headers, json={"content": QUESTION}
    )


def message_count(conn: psycopg.Connection, world: TwoTenants, conversation_id: UUID) -> int:
    return len(messages_of(conn, world.a.id, conversation_id))


def llm_call_count(conn: psycopg.Connection, world: TwoTenants) -> int:
    with conn.transaction():
        set_tenant(conn, world.a.id)
        row = conn.execute(
            "SELECT count(*) FROM llm_calls WHERE tenant_id = %s", (world.a.id,)
        ).fetchone()
    assert row is not None
    return int(row[0])


async def eventually(check: Callable[[], Any], seconds: float = 15.0) -> Any:
    """Await an async check until it returns something truthy (freeing a lock takes a moment)."""
    deadline = time.monotonic() + seconds
    while True:
        result = await check()
        if result:
            return result
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.1)


@pytest.fixture
def lock_engine(app_database_url: SecretStr) -> AsyncEngine:
    engine = build_lock_engine(settings_for(app_database_url))
    assert engine is not None
    return engine


# ---------- the lock itself ----------


# AC30
async def test_a_second_lock_on_one_conversation_is_refused_until_release(
    lock_engine: AsyncEngine,
) -> None:
    conversation = uuid4()
    first = await try_lock_conversation(lock_engine, conversation)
    assert first is not None
    assert await try_lock_conversation(lock_engine, conversation) is None
    other = await try_lock_conversation(lock_engine, uuid4())
    assert other is not None, "another conversation is not affected"

    await first.release()
    await first.release()  # idempotent
    again = await try_lock_conversation(lock_engine, conversation)
    assert again is not None
    await again.release()
    await other.release()


# AC30 (a killed connection frees the lock: Postgres ends the session)
async def test_terminating_the_lock_connection_frees_the_lock(
    lock_engine: AsyncEngine, app_conn: psycopg.Connection
) -> None:
    conversation = uuid4()
    held = await try_lock_conversation(lock_engine, conversation)
    assert held is not None

    # From an app-role connection: the lock connection is the same role, so no extra privilege
    # (such as the CI owner's missing pg_signal_backend) is needed.
    app_conn.execute("SELECT pg_terminate_backend(%s)", (held.backend_pid,))

    async def free() -> Any:
        return await try_lock_conversation(lock_engine, conversation)

    second = await eventually(free)
    await second.release()
    await held.release()  # the unlock fails on the dead connection; it must not raise


# AC30 (G3: a lock nobody releases is ended by the server's own idle timeout)
async def test_a_leaked_lock_is_freed_by_the_idle_session_timeout(
    lock_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lock_module, "LOCK_IDLE_SESSION_TIMEOUT", "1s")
    conversation = uuid4()
    leaked = await try_lock_conversation(lock_engine, conversation)
    assert leaked is not None  # never released

    async def free() -> Any:
        return await try_lock_conversation(lock_engine, conversation)

    second = await eventually(free)
    await second.release()
    await leaked.release()


# ---------- the routes ----------


# AC30 (a customer POST while the lock is held: 409, nothing saved)
async def test_a_message_while_the_conversation_is_busy_is_refused_and_saves_nothing(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    conversation_id = world.a.conversation.id
    before_messages = message_count(owner_conn, world, conversation_id)
    before_calls = llm_call_count(owner_conn, world)
    async with chat_app(settings, ScriptedChatModel()) as app, customer(app, settings, world) as c:
        headers = await csrf_headers(c)
        held = await try_lock_conversation(app.state.lock_engine, conversation_id)
        assert held is not None
        busy = await send(c, conversation_id, headers)
        assert (busy.status_code, busy.json()) == (409, {"detail": "conversation_busy"})
        assert message_count(owner_conn, world, conversation_id) == before_messages
        assert llm_call_count(owner_conn, world) == before_calls

        await held.release()
        ok = await send(c, conversation_id, headers)

    assert ok.status_code == 200
    assert names(parse_sse(ok.text))[-1] == "done"
    assert message_count(owner_conn, world, conversation_id) == before_messages + 2


# AC16 (awaiting review: 409, no message and no model call)
async def test_a_message_while_awaiting_approval_is_refused_and_saves_nothing(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    conversation_id = world.a.conversation.id
    with owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        owner_conn.execute(
            "UPDATE conversations SET status = 'awaiting_approval' WHERE id = %s",
            (conversation_id,),
        )
    before_messages = message_count(owner_conn, world, conversation_id)
    before_calls = llm_call_count(owner_conn, world)
    model = ScriptedChatModel()
    async with chat_app(settings, model) as app, customer(app, settings, world) as c:
        response = await send(c, conversation_id, await csrf_headers(c))

    assert (response.status_code, response.json()) == (409, {"detail": "awaiting_approval"})
    assert message_count(owner_conn, world, conversation_id) == before_messages
    assert llm_call_count(owner_conn, world) == before_calls
    assert model.calls == 0
    # and the lock was never left behind
    engine = build_lock_engine(settings)
    assert engine is not None
    free = await try_lock_conversation(engine, conversation_id)
    assert free is not None
    await free.release()


# AC30 (a request the per-IP limit refuses never opens a lock connection)
async def test_a_rate_limited_request_never_asks_for_the_lock(
    app_database_url: SecretStr, world: TwoTenants, monkeypatch: pytest.MonkeyPatch
) -> None:
    from supportops.api import chat as chat_routes

    settings = settings_for(app_database_url, chat_messages_per_ip_per_hour=1)
    asked = 0
    real = chat_routes.try_lock_conversation

    async def spy(engine: AsyncEngine, conversation_id: UUID) -> Any:
        nonlocal asked
        asked += 1
        return await real(engine, conversation_id)

    monkeypatch.setattr(chat_routes, "try_lock_conversation", spy)
    async with chat_app(settings, ScriptedChatModel()) as app, customer(app, settings, world) as c:
        headers = await csrf_headers(c)
        first = await send(c, world.a.conversation.id, headers)
        second = await send(c, world.a.conversation.id, headers)

    assert (first.status_code, second.status_code) == (200, 429)
    assert asked == 1


# AC30 (G3: a client that leaves before the first event does not leave the conversation locked)
async def test_a_stream_cancelled_before_its_first_event_frees_the_lock(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    conversation_id = world.a.conversation.id
    slow = ScriptedChatModel(delay=30.0)
    async with chat_app(settings, slow) as app, customer(app, settings, world) as c:
        headers = await csrf_headers(c)
        request = asyncio.create_task(send(c, conversation_id, headers))

        async def locked() -> bool:
            probe = await try_lock_conversation(app.state.lock_engine, conversation_id)
            if probe is None:
                return True
            await probe.release()
            return False

        await eventually(locked)  # the turn holds the lock and is waiting for the model
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request

        async def free() -> Any:
            return await try_lock_conversation(app.state.lock_engine, conversation_id)

        again = await eventually(free)
        await again.release()


# AC30 (no deadlock: more simultaneous turns than the app pool's 10 connections all finish)
async def test_twelve_concurrent_turns_all_finish(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = settings_for(app_database_url)
    conversation_ids = [uuid4() for _ in range(12)]
    with owner_conn.transaction():
        set_tenant(owner_conn, world.a.id)
        for conversation_id in conversation_ids:
            insert_conversation(
                owner_conn,
                conversation_id=conversation_id,
                tenant_id=world.a.id,
                customer_id=world.a1.id,
            )
    slow = ScriptedChatModel(delay=1.0)
    async with chat_app(settings, slow) as app, customer(app, settings, world) as c:
        headers = await csrf_headers(c)
        responses = await asyncio.wait_for(
            asyncio.gather(*(send(c, cid, headers) for cid in conversation_ids)), timeout=90
        )

    assert [r.status_code for r in responses] == [200] * 12
    for response in responses:
        order = names(parse_sse(response.text))
        assert "error" not in order and order[-1] == "done"
