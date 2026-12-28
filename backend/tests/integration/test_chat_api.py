"""POST /conversations and POST /chat/{id}/messages over HTTP, with fake models behind the real
wrappers, tracker and budget (spec 04, AC17, AC20, AC29-AC32, AC36, D4, R38-R41, R44).

Per-IP limits are in test_chat_limits.py; here they are set high so they never interfere.
"""

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from support.api import api_client, csrf_headers, insert_admin, session_token, use_session
from support.chat import (
    NOW,
    TENANT_SETTINGS,
    TODAY,
    SpyEmbedder,
    add_chat_chunks,
    chat_pool,
    chat_services,
    chat_settings,
    messages_of,
)
from support.leaks import LeakCounter
from support.llms import ScriptedChatModel
from support.sse import names, parse_sse
from support.tenants import SeededUser, TwoTenants, set_tenant
from supportops.chat.abstain import abstain_message
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.llm.pools import Pool

pytestmark = pytest.mark.integration

TENANT_A_NAME = "Tenant-A"  # the fixture names a tenant slug.title()
TENANT_B_SETTINGS = {"starter_questions": ["B1?", "B2?", "B3?"], "support_contact": "b@b.example"}
QUESTION = "How long do I have to return an item?"
ANSWER_PIECES = ["Returns are accepted ", "within 30 days ", "of delivery [1]."]
MIDNIGHT_FROM_NOW = 8 * 3600 + 30 * 60  # NOW is 15:30 UTC


@pytest.fixture
def world(owner_conn: psycopg.Connection, two_tenants: TwoTenants) -> TwoTenants:
    """Both tenants with the same indexed texts, starter questions and a support contact."""
    add_chat_chunks(owner_conn, two_tenants)
    for tenant_id, settings in (
        (two_tenants.a.id, TENANT_SETTINGS),
        (two_tenants.b.id, TENANT_B_SETTINGS),
    ):
        with owner_conn.transaction():
            set_tenant(owner_conn, tenant_id)
            owner_conn.execute(
                "UPDATE tenants SET settings = settings || %s::jsonb WHERE id = %s",
                (json.dumps(settings), tenant_id),
            )
    return two_tenants


def api_chat_settings(app_database_url: SecretStr, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_database_url": app_database_url,
        "chat_messages_per_ip_per_hour": 1000,
        "chat_messages_per_ip_per_day": 1000,
    }
    values.update(overrides)
    return chat_settings(**values)


@asynccontextmanager
async def chat_app(settings: Settings, services: ChatServices) -> AsyncIterator[FastAPI]:
    """The real app with fake chat services and the clock frozen at NOW."""
    from supportops.main import create_app

    app = create_app(settings, chat_services=services, clock=lambda: NOW)
    try:
        yield app
    finally:
        await app.state.database.engine.dispose()


@asynccontextmanager
async def signed_in(
    app: FastAPI, settings: Settings, tenant_id: UUID, user: SeededUser
) -> AsyncIterator[AsyncClient]:
    async with api_client(app) as client:
        use_session(client, session_token(settings, tenant_id=tenant_id, user_id=user.id))
        yield client


async def start(client: AsyncClient, **body: Any) -> Response:
    headers = await csrf_headers(client)
    if body:
        return await client.post("/conversations", headers=headers, json=body)
    return await client.post("/conversations", headers=headers)


async def send(
    client: AsyncClient, conversation_id: UUID | str, content: str, *, csrf: bool = True
) -> Response:
    headers = await csrf_headers(client) if csrf else {}
    return await client.post(
        f"/chat/{conversation_id}/messages", headers=headers, json={"content": content}
    )


def conversations_of(conn: psycopg.Connection, tenant_id: UUID, customer_id: UUID) -> int:
    with conn.transaction():
        set_tenant(conn, tenant_id)
        row = conn.execute(
            "SELECT count(*) FROM conversations WHERE tenant_id = %s AND customer_id = %s",
            (tenant_id, customer_id),
        ).fetchone()
    assert row is not None
    return int(row[0])


def conversation_row(
    conn: psycopg.Connection, tenant_id: UUID, conversation_id: str
) -> tuple[UUID, UUID] | None:
    with conn.transaction():
        set_tenant(conn, tenant_id)
        row = conn.execute(
            "SELECT tenant_id, customer_id FROM conversations WHERE id = %s", (conversation_id,)
        ).fetchone()
    return None if row is None else (row[0], row[1])


def fill_pools(conn: psycopg.Connection, pools: Sequence[Pool]) -> None:
    """Use up every pool's requests for today, as the owner (rate_counters has no RLS)."""
    for pool in pools:
        conn.execute(
            "INSERT INTO rate_counters (scope, key, window_start, count)"
            " VALUES ('llm_model_day', %s, %s, %s)"
            " ON CONFLICT (scope, key, window_start) DO UPDATE SET count = EXCLUDED.count",
            (pool.key, TODAY, pool.daily_request_cap),
        )


def services_for(
    settings: Settings, models: Sequence[BaseChatModel], **kwargs: Any
) -> ChatServices:
    return chat_services(settings, models, **kwargs)


# ---------------------------------------------------------------------------- POST /conversations


# AC29
async def test_a_customer_starts_a_conversation_from_the_session_only(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = api_chat_settings(app_database_url)
    a, a1 = world.a, world.a1
    async with (
        chat_app(settings, services_for(settings, [ScriptedChatModel()])) as app,
        signed_in(app, settings, a.id, a1) as client,
    ):
        response = await start(client, tenant_id=str(world.b.id), customer_id=str(world.a2.id))

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"id", "starter_questions"}
    assert body["starter_questions"] == TENANT_SETTINGS["starter_questions"]
    assert conversation_row(owner_conn, a.id, body["id"]) == (a.id, a1.id)


# AC29
@pytest.mark.parametrize(
    ("who", "expected"),
    [
        pytest.param("nobody", 401, id="no-session"),
        pytest.param("admin", 403, id="admin"),
        pytest.param("customer-without-csrf", 403, id="missing-csrf"),
    ],
)
async def test_refused_conversation_starts_write_nothing(
    who: str,
    expected: int,
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
) -> None:
    settings = api_chat_settings(app_database_url)
    a = world.a
    admin = insert_admin(owner_conn, a.id)
    tokens = {
        "admin": session_token(settings, role="admin", tenant_id=a.id, user_id=admin),
        "customer-without-csrf": session_token(settings, tenant_id=a.id, user_id=world.a1.id),
    }
    before = conversations_of(owner_conn, a.id, world.a1.id)
    async with (
        chat_app(settings, services_for(settings, [ScriptedChatModel()])) as app,
        api_client(app) as client,
    ):
        if who in tokens:
            use_session(client, tokens[who])
        if who == "customer-without-csrf":
            response = await client.post("/conversations")
        else:
            response = await start(client)

    assert response.status_code == expected
    assert conversations_of(owner_conn, a.id, world.a1.id) == before


# D4
async def test_the_conversation_cap_refuses_one_customer_only(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = api_chat_settings(app_database_url, chat_max_conversations_per_customer=2)
    a = world.a
    before = conversations_of(owner_conn, a.id, world.a2.id)
    assert before == 0
    async with chat_app(settings, services_for(settings, [ScriptedChatModel()])) as app:
        async with signed_in(app, settings, a.id, world.a2) as client:
            first, second, third = [await start(client) for _ in range(3)]
        async with signed_in(app, settings, world.b.id, world.b1) as other:
            elsewhere = await start(other)

    assert (first.status_code, second.status_code) == (201, 201)
    assert (third.status_code, third.json()) == (429, {"detail": "Too many conversations"})
    assert "retry-after" not in third.headers
    assert conversations_of(owner_conn, a.id, world.a2.id) == 2
    assert elsewhere.status_code == 201


# D4 (the row lock serializes one customer's creates, so parallel requests can't pass the cap)
async def test_parallel_starts_never_pass_the_cap(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = api_chat_settings(app_database_url, chat_max_conversations_per_customer=2)
    a = world.a
    async with (
        chat_app(settings, services_for(settings, [ScriptedChatModel()])) as app,
        signed_in(app, settings, a.id, world.a2) as client,
    ):
        headers = await csrf_headers(client)
        responses = await asyncio.gather(
            *(client.post("/conversations", headers=headers) for _ in range(5))
        )

    assert sorted(r.status_code for r in responses) == [201, 201, 429, 429, 429]
    assert conversations_of(owner_conn, a.id, world.a2.id) == 2


# AC29 (isolation probe: a forged body can't place the row in another tenant or customer)
async def test_a_forged_body_cannot_create_in_another_tenant(
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    settings = api_chat_settings(app_database_url)
    b = world.b
    async with (
        chat_app(settings, services_for(settings, [ScriptedChatModel()])) as app,
        signed_in(app, settings, b.id, world.b1) as client,
    ):
        response = await start(client, tenant_id=str(world.a.id), customer_id=str(world.a1.id))

    assert response.status_code == 201
    assert response.json()["starter_questions"] == TENANT_B_SETTINGS["starter_questions"]
    row = conversation_row(owner_conn, b.id, response.json()["id"])
    assert row == (b.id, world.b1.id)
    probe = "POST /conversations (B1 forging A1)"
    assert leak_counter.record(probe, set(row), {world.a.id, world.a1.id}) == 0


# ------------------------------------------------------------------- POST /chat/{id}/messages


# AC30
@pytest.mark.parametrize(
    "intruder",
    [
        pytest.param("same-tenant-customer", id="customer-X-to-Y"),
        pytest.param("other-tenant-customer", id="pm-to-veloura"),
    ],
)
async def test_someone_elses_conversation_is_not_found(
    intruder: str,
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
) -> None:
    settings = api_chat_settings(app_database_url)
    model = ScriptedChatModel()
    a, target = world.a, world.a.conversation.id  # owned by A1
    tenant_id, user = (
        (a.id, world.a2) if intruder == "same-tenant-customer" else (world.b.id, world.b1)
    )
    before = len(messages_of(owner_conn, a.id, target))
    async with (
        chat_app(settings, services_for(settings, [model])) as app,
        signed_in(app, settings, tenant_id, user) as client,
    ):
        response = await send(client, target, QUESTION)

    assert (response.status_code, response.json()) == (404, {"detail": "Not found"})
    assert len(messages_of(owner_conn, a.id, target)) == before
    assert model.calls == 0


# AC30
@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param("x" * 1001, 422, id="over-CHAT_MAX_MESSAGE_CHARS"),
        pytest.param("   \n\t ", 422, id="blank"),
        pytest.param("", 422, id="empty"),
    ],
)
async def test_bad_messages_are_refused_before_anything_is_written(
    content: str,
    expected: int,
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
) -> None:
    settings = api_chat_settings(app_database_url, chat_max_message_chars=1000)
    model = ScriptedChatModel()
    a, conversation = world.a, world.a.conversation.id
    before = len(messages_of(owner_conn, a.id, conversation))
    async with (
        chat_app(settings, services_for(settings, [model])) as app,
        signed_in(app, settings, a.id, world.a1) as client,
    ):
        response = await send(client, conversation, content)

    assert response.status_code == expected
    assert len(messages_of(owner_conn, a.id, conversation)) == before
    assert model.calls == 0


# AC30
@pytest.mark.parametrize(
    ("who", "expected"),
    [
        pytest.param("nobody", 401, id="no-session"),
        pytest.param("admin", 403, id="admin"),
        pytest.param("customer-without-csrf", 403, id="missing-csrf"),
    ],
)
async def test_refused_senders_write_nothing(
    who: str,
    expected: int,
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
) -> None:
    settings = api_chat_settings(app_database_url)
    model = ScriptedChatModel()
    a, conversation = world.a, world.a.conversation.id
    admin = insert_admin(owner_conn, a.id)
    tokens = {
        "admin": session_token(settings, role="admin", tenant_id=a.id, user_id=admin),
        "customer-without-csrf": session_token(settings, tenant_id=a.id, user_id=world.a1.id),
    }
    before = len(messages_of(owner_conn, a.id, conversation))
    async with (
        chat_app(settings, services_for(settings, [model])) as app,
        api_client(app) as client,
    ):
        if who in tokens:
            use_session(client, tokens[who])
        response = await send(client, conversation, QUESTION, csrf=who != "customer-without-csrf")

    assert response.status_code == expected
    assert len(messages_of(owner_conn, a.id, conversation)) == before
    assert model.calls == 0


# AC17
async def test_without_a_groq_key_chat_is_503_and_no_model_is_built(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = api_chat_settings(app_database_url, groq_api_key=None)
    services = services_for(settings, [ScriptedChatModel()])
    built: list[int] = []
    real_chain = services.answer_chain

    def spy_chain() -> Any:
        built.append(1)
        return real_chain()

    services.answer_chain = spy_chain
    a, conversation = world.a, world.a.conversation.id
    before = len(messages_of(owner_conn, a.id, conversation))
    async with (
        chat_app(settings, services) as app,
        signed_in(app, settings, a.id, world.a1) as client,
    ):
        response = await send(client, conversation, QUESTION)

    assert (response.status_code, response.json()) == (503, {"detail": "Chat is not configured"})
    assert built == []
    assert len(messages_of(owner_conn, a.id, conversation)) == before


# AC20
async def test_full_pools_give_429_until_utc_midnight(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    settings = api_chat_settings(app_database_url)
    pools = [chat_pool(1, requests=1), chat_pool(2, requests=1)]
    models = [ScriptedChatModel(), ScriptedChatModel()]
    fill_pools(owner_conn, pools)
    a, conversation = world.a, world.a.conversation.id
    before = len(messages_of(owner_conn, a.id, conversation))
    async with (
        chat_app(settings, services_for(settings, models, pools=pools)) as app,
        signed_in(app, settings, a.id, world.a1) as client,
    ):
        response = await send(client, conversation, QUESTION)

    assert (response.status_code, response.json()) == (429, {"detail": "budget_exhausted"})
    assert response.headers["retry-after"] == str(MIDNIGHT_FROM_NOW)
    assert len(messages_of(owner_conn, a.id, conversation)) == before
    assert [model.calls for model in models] == [0, 0]


async def chat_turn(
    app_database_url: SecretStr,
    world: TwoTenants,
    models: Sequence[BaseChatModel],
    content: str = QUESTION,
    **kwargs: Any,
) -> list[tuple[str, dict[str, Any]]]:
    """One message from A1 in a new conversation; the parsed SSE events."""
    overrides = kwargs.pop("settings", {})
    settings = api_chat_settings(app_database_url, **overrides)
    async with (
        chat_app(settings, services_for(settings, models, **kwargs)) as app,
        signed_in(app, settings, world.a.id, world.a1) as client,
    ):
        started = await start(client)
        assert started.status_code == 201
        response = await send(client, started.json()["id"], content)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-accel-buffering"] == "no"
    return parse_sse(response.text)


def without_intent(events: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
    """Check the leading `intent` event once, then drop it so positions match the old order."""
    assert events[0] == ("intent", {"intent": "question"})
    return events[1:]


# AC31, AC36
async def test_an_answer_streams_tokens_then_citations_suggestions_and_done(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    events = await chat_turn(app_database_url, world, [ScriptedChatModel(pieces=ANSWER_PIECES)])

    order = names(events)
    assert order == ["intent", "token", "token", "token", "citation", "suggestions", "done"]
    events = without_intent(events)
    assert "".join(data["text"] for name, data in events if name == "token") == "".join(
        ANSWER_PIECES
    )
    citation = events[3][1]
    assert set(citation) == {"label", "chunk_id", "document_id", "title", "excerpt"}
    assert citation["label"] == 1
    suggestions = events[4][1]
    assert suggestions == {
        "items": TENANT_SETTINGS["starter_questions"][:3],
        "human_offer": None,
    }
    done = events[5][1]
    assert done["abstained"] is False
    assert done["reason"] is None
    assert UUID(done["message_id"])


# AC31, AC36
async def test_an_abstained_turn_offers_the_tenants_contact(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    model = ScriptedChatModel()
    events = await chat_turn(
        app_database_url, world, [model], settings={"abstain_min_rerank_score": 100.0}
    )

    assert names(events) == ["intent", "token", "suggestions", "done"]
    events = without_intent(events)
    assert events[0][1] == {"text": abstain_message(TENANT_A_NAME)}
    suggestions = events[1][1]
    assert len(suggestions["items"]) <= 3
    assert suggestions["human_offer"] == {
        "label": "Talk to a person",
        "contact": TENANT_SETTINGS["support_contact"],
    }
    assert events[2][1]["abstained"] is True
    assert events[2][1]["reason"] == "low_score"
    assert model.calls == 0


# AC31
async def test_an_unknown_label_is_replaced_once(
    app_database_url: SecretStr, world: TwoTenants
) -> None:
    model = ScriptedChatModel(pieces=["Returns take ", "30 days [7]."])
    events = await chat_turn(app_database_url, world, [model])

    assert names(events) == ["intent", "token", "token", "replace", "suggestions", "done"]
    events = without_intent(events)
    assert events[2][1] == {"text": abstain_message(TENANT_A_NAME), "reason": "citation_check"}
    assert events[3][1]["human_offer"] is not None
    assert events[4][1]["abstained"] is True
    assert events[4][1]["reason"] == "citation_check"


class PoolFillingEmbedder(SpyEmbedder):
    """Uses up the pools while the question is embedded: after the route's pre-check, before
    any model reserves. A test hook for the "pool full mid-turn" race."""

    def __init__(self, fill: Callable[[], None]) -> None:
        super().__init__()
        self._fill = fill

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self._fill()
        return super().embed(texts)


# AC31 (a budget refusal mid-turn ends with one error and no done)
async def test_a_budget_refusal_mid_turn_ends_with_one_error(
    app_database_url: SecretStr, owner_conn: psycopg.Connection, world: TwoTenants
) -> None:
    pools = [chat_pool(1, requests=1)]
    model = ScriptedChatModel()
    embedder = PoolFillingEmbedder(lambda: fill_pools(owner_conn, pools))

    events = await chat_turn(app_database_url, world, [model], pools=pools, embedder=embedder)

    assert names(events) == ["intent", "error"]  # routed, then the budget ran out
    events = without_intent(events)
    assert events[0][1]["code"] == "budget_exhausted"
    assert model.calls == 0


# AC32 (a Veloura customer asking about the PM app's product never gets a PM chunk cited)
async def test_another_tenants_chunks_are_never_cited(
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    b_chunks = _chunk_ids(owner_conn, world.b.id)
    model = ScriptedChatModel(pieces=["Gift cards ", "never expire [1][2][3][4][5]."])
    events = await chat_turn(
        app_database_url, world, [model], content="Do Planloom gift cards ever expire?"
    )

    cited = {UUID(data["chunk_id"]) for name, data in events if name == "citation"}
    assert cited, "the probe must see citations to be meaningful"
    assert leak_counter.record("chat citations (A1 against tenant B)", cited, b_chunks) == 0


def _chunk_ids(conn: psycopg.Connection, tenant_id: UUID) -> set[UUID]:
    with conn.transaction():
        set_tenant(conn, tenant_id)
        rows = conn.execute("SELECT id FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()
    return {row[0] for row in rows}
