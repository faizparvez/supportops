"""The per-IP chat message limit: one hour window and one UTC-day window (spec 04, AC33, R25, R40).

Two groups: `count_chat_message` itself (names start `test_count_chat_message_`), then the same
limits over HTTP, where a refused message is a 429 with `Retry-After` and no stream.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, session_token, use_session
from support.chat import NOW, TENANT_SETTINGS, add_chat_chunks, chat_services, chat_settings
from support.counters import read_counter
from support.llms import ScriptedChatModel
from support.tenants import TwoTenants, set_tenant
from supportops.config import Settings
from supportops.ratelimit.limits import LimitReached, count_chat_message

pytestmark = pytest.mark.integration

IP_A = "a" * 64
IP_B = "b" * 64
HOUR_START = datetime(2026, 12, 22, 15, tzinfo=UTC)
DAY_START = datetime(2026, 12, 22, tzinfo=UTC)
TO_END_OF_HOUR = 30 * 60  # NOW is 15:30 UTC
TO_MIDNIGHT = 8 * 3600 + 30 * 60


def limit_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "chat_messages_per_ip_per_hour": 1000,
        "chat_messages_per_ip_per_day": 1000,
    }
    values.update(overrides)
    return chat_settings(**values)


def counts(conn: psycopg.Connection, ip_hash: str) -> tuple[int, int]:
    hour = read_counter(conn, scope="chat_ip_hour", key=ip_hash, window=HOUR_START)
    day = read_counter(conn, scope="chat_ip_day", key=ip_hash, window=DAY_START)
    return (hour.count if hour else 0, day.count if day else 0)


# -------------------------------------------------------------------------- count_chat_message


# AC33
async def test_count_chat_message_refuses_past_the_hour_limit(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    settings = limit_settings(chat_messages_per_ip_per_hour=3)
    for _ in range(3):
        await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)

    with pytest.raises(LimitReached) as refused:
        await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)

    assert refused.value.retry_after == TO_END_OF_HOUR
    assert counts(owner_conn, IP_A) == (3, 3)


# AC33
async def test_count_chat_message_refuses_past_the_day_limit(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    settings = limit_settings(chat_messages_per_ip_per_day=5)
    # Spread over the day, so the hour window never fills.
    for hour in range(5):
        await count_chat_message(
            app_engine, settings, ip_hash=IP_A, now=DAY_START + timedelta(hours=hour)
        )

    with pytest.raises(LimitReached) as refused:
        await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)

    assert refused.value.retry_after == TO_MIDNIGHT


# AC33 (a refusal by the day window rolls back the hour window's count too)
async def test_count_chat_message_refused_leaves_both_counters_unchanged(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    settings = limit_settings(chat_messages_per_ip_per_day=2)
    for _ in range(2):
        await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)
    before = counts(owner_conn, IP_A)

    with pytest.raises(LimitReached):
        await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)

    assert before == (2, 2)
    assert counts(owner_conn, IP_A) == before


# AC33
async def test_count_chat_message_counts_each_ip_on_its_own(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    settings = limit_settings(chat_messages_per_ip_per_hour=1)
    await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)
    with pytest.raises(LimitReached):
        await count_chat_message(app_engine, settings, ip_hash=IP_A, now=NOW)

    await count_chat_message(app_engine, settings, ip_hash=IP_B, now=NOW)

    assert counts(owner_conn, IP_B) == (1, 1)


# ------------------------------------------------------------------------------- over HTTP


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


@asynccontextmanager
async def chat_app(settings: Settings) -> AsyncIterator[FastAPI]:
    from supportops.main import create_app

    models = [ScriptedChatModel(pieces=["Returns are accepted within 30 days [1]."])]
    services = chat_services(settings, models)
    # A fresh model per turn isn't needed: ScriptedChatModel streams the same pieces each time.
    app = create_app(settings, chat_services=services, clock=lambda: NOW)
    try:
        yield app
    finally:
        await app.state.database.engine.dispose()


@asynccontextmanager
async def customer(
    app: FastAPI, settings: Settings, world: TwoTenants, ip: str
) -> AsyncIterator[AsyncClient]:
    async with api_client(app, client_ip=ip) as client:
        use_session(client, session_token(settings, tenant_id=world.a.id, user_id=world.a1.id))
        yield client


async def send(client: AsyncClient, conversation_id: str) -> int:
    response = await client.post(
        f"/chat/{conversation_id}/messages",
        headers=await csrf_headers(client),
        json={"content": "How long do I have to return an item?"},
    )
    return response.status_code


async def refused(client: AsyncClient, conversation_id: str) -> tuple[int, Any, str | None, str]:
    response = await client.post(
        f"/chat/{conversation_id}/messages",
        headers=await csrf_headers(client),
        json={"content": "How long do I have to return an item?"},
    )
    return (
        response.status_code,
        response.json()
        if response.headers.get("content-type", "").startswith("application/json")
        else None,
        response.headers.get("retry-after"),
        response.headers.get("content-type", ""),
    )


def http_settings(app_database_url: SecretStr, **overrides: Any) -> Settings:
    return limit_settings(app_database_url=app_database_url, **overrides)


# AC33
async def test_the_fourth_message_in_an_hour_is_429(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    settings = http_settings(app_database_url, chat_messages_per_ip_per_hour=3)
    conversation = str(world.a.conversation.id)
    async with chat_app(settings) as app:
        async with customer(app, settings, world, "198.51.100.1") as client:
            sent = [await send(client, conversation) for _ in range(3)]
            fourth = await refused(client, conversation)
        async with customer(app, settings, world, "198.51.100.2") as other:
            elsewhere = await send(other, conversation)

    assert sent == [200, 200, 200]
    status, body, retry_after, content_type = fourth
    assert (status, body) == (429, {"detail": "Too many messages"})
    assert retry_after == str(TO_END_OF_HOUR)
    assert not content_type.startswith("text/event-stream")
    assert elsewhere == 200


# AC33
async def test_the_sixth_message_in_a_utc_day_is_429_until_midnight(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    settings = http_settings(app_database_url, chat_messages_per_ip_per_day=5)
    conversation = str(world.a.conversation.id)
    async with chat_app(settings) as app:
        async with customer(app, settings, world, "198.51.100.1") as client:
            sent = [await send(client, conversation) for _ in range(5)]
            sixth = await refused(client, conversation)
        async with customer(app, settings, world, "198.51.100.2") as other:
            elsewhere = await send(other, conversation)

    assert sent == [200] * 5
    status, body, retry_after, _ = sixth
    assert (status, body) == (429, {"detail": "Too many messages"})
    assert retry_after == str(TO_MIDNIGHT)
    assert elsewhere == 200
