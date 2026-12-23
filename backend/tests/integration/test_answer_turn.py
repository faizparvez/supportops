"""One chat turn end to end with fake models: grounded answer, citation check, history and
disconnects (spec 04, AC16b, AC23, AC26, AC27, AC34, R33-R37, R42)."""

import asyncio
from typing import Any

import anyio
import psycopg
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from support.chat import (
    NOW,
    TENANT_NAME,
    TODAY,
    SpyEmbedder,
    add_chat_chunks,
    chat_pool,
    chat_services,
    chat_settings,
    messages_of,
    new_conversation,
    principal_of,
    turn,
)
from support.counters import CounterRow, read_counter
from support.leaks import LeakCounter
from support.llms import ScriptedChatModel, llm_call_rows
from support.tenants import TwoTenants
from supportops.chat.abstain import abstain_message
from supportops.chat.events import (
    CitationEvent,
    DoneEvent,
    ErrorEvent,
    ReplaceEvent,
    SuggestionsEvent,
    TokenEvent,
)
from supportops.chat.handler import TurnResult, answer_turn
from supportops.chat.ownership import OwnedConversation
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.llm import budget
from supportops.retrieval.retriever import ChunkRetriever

pytestmark = pytest.mark.integration

ANSWER = "Returns are accepted within 30 days [1]."
REASONING = "SECRET-REASONING the customer must never see"


async def collect(
    engine: AsyncEngine,
    settings: Settings,
    services: ChatServices,
    conversation: OwnedConversation,
    world: TwoTenants,
    content: str = "How long do I have to return an item?",
    result: TurnResult | None = None,
) -> list[Any]:
    return [
        event
        async for event in answer_turn(
            turn(conversation, world.a1, content),
            engine=engine,
            settings=settings,
            services=services,
            clock=lambda: NOW,
            result=result,
        )
    ]


def counter(conn: psycopg.Connection, n: int = 1) -> CounterRow | None:
    return read_counter(conn, scope="llm_model_day", key=chat_pool(n).key, window=TODAY)


# AC26
async def test_an_unknown_label_is_replaced_by_the_abstain_message(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    services = chat_services(
        settings, [ScriptedChatModel(pieces=["Returns take ", "30 days [7]."])]
    )
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)
    result = TurnResult()

    events = await collect(app_engine, settings, services, conversation, two_tenants, result=result)

    text = abstain_message(TENANT_NAME)
    assert [type(e) for e in events] == [
        TokenEvent,
        TokenEvent,
        ReplaceEvent,
        SuggestionsEvent,
        DoneEvent,
    ]
    assert events[2] == ReplaceEvent(text=text, reason="citation_check")
    assert events[3].human_offer is not None
    assert (events[4].abstained, events[4].reason) == (True, "citation_check")
    assert (result.abstained, result.reason) == (True, "citation_check")
    assert result.llm_call_id is not None
    saved = messages_of(owner_conn, two_tenants.a.id, conversation.id)
    assert [m["content"] for m in saved if m["role"] == "assistant"] == [text]


# AC27 (and the leak check: every cited chunk is tenant A's)
async def test_a_grounded_answer_is_saved_with_its_citation(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    chunk_ids = add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    services = chat_services(
        settings, [ScriptedChatModel(pieces=["Returns are accepted ", "within 30 days [1]."])]
    )
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)
    retriever = await ChunkRetriever.for_principal(
        principal_of(two_tenants.a.id, two_tenants.a1), app_engine, services.models, settings
    )
    expected = (await retriever.retrieve("How long do I have to return an item?"))[0]

    events = await collect(app_engine, settings, services, conversation, two_tenants)

    assert [type(e) for e in events] == [
        TokenEvent,
        TokenEvent,
        CitationEvent,
        SuggestionsEvent,
        DoneEvent,
    ]
    citation = events[2]
    assert (citation.label, citation.chunk_id, citation.document_id) == (
        1,
        expected.chunk_id,
        expected.document_id,
    )
    assert events[3].human_offer is None
    assert events[3].items == ["Q1?", "Q2?", "Q3?"]
    assert (events[4].abstained, events[4].reason) == (False, None)
    assert leak_counter.record("answer_turn: citations", [citation.chunk_id], chunk_ids["b"]) == 0
    assert citation.chunk_id in chunk_ids["a"]
    user, assistant = messages_of(owner_conn, two_tenants.a.id, conversation.id)
    assert (user["role"], assistant["role"]) == ("user", "assistant")
    assert assistant["content"] == ANSWER
    assert assistant["citations"] == [
        {
            "label": 1,
            "chunk_id": str(expected.chunk_id),
            "document_id": str(expected.document_id),
            "title": expected.title,
        }
    ]
    assert assistant["latency_ms"] is not None and assistant["latency_ms"] >= 0
    assert user["created_at"] < assistant["created_at"]
    assert events[4].message_id == assistant["id"]


# AC23 (the retriever gets exactly the latest message, not the history)
async def test_a_lenticular_marker_passes_and_the_normalised_text_is_saved(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    """gpt-oss-120b's 【1】 style (2026-12-23 diagnostic): streamed as written, saved as [1]."""
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    services = chat_services(
        settings,
        [ScriptedChatModel(pieces=["Returns are accepted\u202fwithin ", "30 days【1】."])],
    )
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    events = await collect(app_engine, settings, services, conversation, two_tenants)

    assert [type(e) for e in events] == [
        TokenEvent,
        TokenEvent,
        CitationEvent,
        SuggestionsEvent,
        DoneEvent,
    ]
    assert events[1].text == "30 days【1】."
    assert (events[4].abstained, events[4].reason) == (False, None)
    assistant = messages_of(owner_conn, two_tenants.a.id, conversation.id)[-1]
    assert assistant["content"] == "Returns are accepted within 30 days[1]."


async def test_the_retriever_gets_only_the_latest_message(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    spy = SpyEmbedder()
    model = ScriptedChatModel(pieces=[ANSWER])
    services = chat_services(settings, [model], embedder=spy)
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    await collect(app_engine, settings, services, conversation, two_tenants, "First question?")
    await collect(app_engine, settings, services, conversation, two_tenants, "Second question?")

    assert spy.texts == ["First question?", "Second question?"]
    history = [m.content for m in model.seen[1:-1]]
    assert history == ["First question?", ANSWER], "the earlier turn is history, the new one isn't"


# AC16b
async def test_streamed_reasoning_never_reaches_a_token_or_the_saved_text(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    services = chat_services(settings, [ScriptedChatModel(pieces=[ANSWER], reasoning=REASONING)])
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    events = await collect(app_engine, settings, services, conversation, two_tenants)

    assert all(REASONING not in e.text for e in events if isinstance(e, TokenEvent))
    saved = messages_of(owner_conn, two_tenants.a.id, conversation.id)
    assert all(REASONING not in m["content"] for m in saved)
    assert saved[-1]["content"] == ANSWER


# ---------- Disconnects (AC34, R42) ----------


def assistant_count(
    conn: psycopg.Connection, world: TwoTenants, conversation: OwnedConversation
) -> int:
    return sum(m["role"] == "assistant" for m in messages_of(conn, world.a.id, conversation.id))


async def test_aclose_after_the_first_token_saves_nothing_and_releases(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    services = chat_services(
        settings, [ScriptedChatModel(pieces=["Returns ", "are ", "accepted [1]."])]
    )
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)
    stream = answer_turn(
        turn(conversation, two_tenants.a1, "How long?"),
        engine=app_engine,
        settings=settings,
        services=services,
        clock=lambda: NOW,
    )

    assert await anext(stream) == TokenEvent(text="Returns ")
    await stream.aclose()

    assert assistant_count(owner_conn, two_tenants, conversation) == 0
    assert counter(owner_conn) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


async def test_a_cancelled_task_saves_nothing_and_releases(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    sent = asyncio.Event()
    model = ScriptedChatModel(pieces=["Returns ", "are "], hang_after=1, sent=sent)
    services = chat_services(settings, [model])
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    task = asyncio.create_task(collect(app_engine, settings, services, conversation, two_tenants))
    await asyncio.wait_for(sent.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert assistant_count(owner_conn, two_tenants, conversation) == 0
    assert counter(owner_conn) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)


# AC34 (the way sse-starlette cancels: an anyio scope, level-triggered; needs the shield)
async def test_an_anyio_cancel_scope_restores_tokens_and_writes_the_error_row(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    model = ScriptedChatModel(pieces=["Returns ", "are "], hang_after=1)
    services = chat_services(settings, [model])
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)
    received: list[object] = []

    async def consume(scope: anyio.CancelScope) -> None:
        async for event in answer_turn(
            turn(conversation, two_tenants.a1, "How long?"),
            engine=app_engine,
            settings=settings,
            services=services,
            clock=lambda: NOW,
        ):
            received.append(event)
            scope.cancel()

    with anyio.fail_after(60):
        async with anyio.create_task_group() as group:
            group.start_soon(consume, group.cancel_scope)

    assert received == [TokenEvent(text="Returns ")]
    assert assistant_count(owner_conn, two_tenants, conversation) == 0
    assert counter(owner_conn) == CounterRow(count=1, tokens_reserved=0, tokens_used=0)
    rows = [
        r
        for r in llm_call_rows(owner_conn, two_tenants.a.id)
        if r["conversation_id"] == conversation.id
    ]
    assert [r["status"] for r in rows] == ["error"]


async def test_a_database_error_while_reserving_is_provider_error_not_budget_exhausted(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    model = ScriptedChatModel(pieces=[ANSWER])
    services = chat_services(settings, [model])
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    async def unreachable(*args: object, **kwargs: object) -> None:
        raise OperationalError("SELECT", {}, Exception("failed to resolve host"))

    monkeypatch.setattr(budget, "reserve", unreachable)

    events = await collect(app_engine, settings, services, conversation, two_tenants)

    assert [type(e) for e in events] == [ErrorEvent]
    assert events[0].code == "provider_error"
    assert model.calls == 0
