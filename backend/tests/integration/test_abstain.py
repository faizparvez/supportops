"""Abstain in code before any model call when retrieval is weak (spec 04, AC25, R33, R36)."""

import psycopg
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.chat import (
    NOW,
    TENANT_NAME,
    add_chat_chunks,
    chat_services,
    chat_settings,
    messages_of,
    new_conversation,
    turn,
)
from support.embedders import FakeEmbedder
from support.llms import ScriptedChatModel
from support.rerankers import FakeReranker
from support.tenants import TwoTenants
from supportops.chat.abstain import abstain_message
from supportops.chat.events import DoneEvent, HumanOffer, SuggestionsEvent, TokenEvent
from supportops.chat.handler import TurnResult, answer_turn
from supportops.chat.services import ChatServices
from supportops.config import Settings

pytestmark = pytest.mark.integration


async def run_turn(
    engine: AsyncEngine, world: TwoTenants, settings: Settings, services: ChatServices
) -> tuple[list[object], TurnResult, object]:
    conversation = await new_conversation(engine, world.a.id, world.a1)
    result = TurnResult()
    events = [
        event
        async for event in answer_turn(
            turn(conversation, world.a1, "Do you price-match Nike?"),
            engine=engine,
            settings=settings,
            services=services,
            clock=lambda: NOW,
            result=result,
        )
    ]
    return events, result, conversation


def assert_abstained(
    events: list[object], result: TurnResult, reason: str, model: ScriptedChatModel
) -> None:
    text = abstain_message(TENANT_NAME)
    assert [type(e) for e in events] == [TokenEvent, SuggestionsEvent, DoneEvent]
    token, suggestions, done = events
    assert token == TokenEvent(text=text)
    assert isinstance(suggestions, SuggestionsEvent)
    assert suggestions.items == ["Q1?", "Q2?", "Q3?"]
    assert suggestions.human_offer == HumanOffer(
        label="Talk to a person", contact="help@tenant-a.example"
    )
    assert isinstance(done, DoneEvent)
    assert (done.abstained, done.reason) == (True, reason)
    assert (result.abstained, result.reason, result.llm_call_id) == (True, reason, None)
    assert result.message_id == done.message_id
    assert model.calls == 0


# AC25 (reranker on: a low rerank score abstains even with a high cosine)
async def test_reranker_on_low_rerank_score_abstains_despite_a_high_cosine(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings(abstain_min_rerank_score=0.0, abstain_min_cosine=-1.0)
    model = ScriptedChatModel()
    services = chat_services(settings, [model], reranker=FakeReranker({}, default=-5.0))

    events, result, conversation = await run_turn(app_engine, two_tenants, settings, services)

    assert_abstained(events, result, "low_score", model)
    saved = messages_of(owner_conn, two_tenants.a.id, conversation.id)
    assert [(m["role"], m["content"]) for m in saved] == [
        ("user", "Do you price-match Nike?"),
        ("assistant", abstain_message(TENANT_NAME)),
    ]
    assert saved[1]["latency_ms"] is not None
    assert saved[1]["citations"] == []


# AC25 (reranker off: a low cosine abstains)
async def test_reranker_off_low_cosine_abstains(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings(reranker_enabled=False, abstain_min_cosine=0.99)
    model = ScriptedChatModel()
    services = chat_services(settings, [model])

    events, result, _ = await run_turn(app_engine, two_tenants, settings, services)

    assert_abstained(events, result, "low_score", model)


# AC25 (no chunks at all)
async def test_no_chunks_abstains(
    app_engine: AsyncEngine, owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    settings = chat_settings()
    model = ScriptedChatModel()
    services = chat_services(
        settings, [model], embedder=FakeEmbedder(model_id="test/no-chunks-for-this-model")
    )

    events, result, _ = await run_turn(app_engine, two_tenants, settings, services)

    assert_abstained(events, result, "no_chunks", model)
