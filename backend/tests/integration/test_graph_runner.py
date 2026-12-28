"""The graph runner with fake models (spec 06, phase A: AC1, AC3, AC4, AC27, AC36).

Phase A is the M3 answer moved into a one-node graph, so these tests prove the move changed
nothing a customer or an auditor can see, that the checkpointer survives a restart, and that it
can only be reached through the ownership guard.
"""

import asyncio
import dataclasses
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, session_token, use_session
from support.chat import (
    NOW,
    add_chat_chunks,
    chat_services,
    chat_settings,
    messages_of,
    new_conversation,
    turn,
)
from support.graph import (
    checkpoint_settings,
    thread_rows,
    turn_context,
)
from support.llms import ScriptedChatModel, llm_call_rows
from support.tenants import TwoTenants
from supportops.chat.events import DoneEvent, IntentEvent
from supportops.chat.handler import answer_turn
from supportops.db.engine import build_engine
from supportops.graph.runner import GraphRunner, TurnInput, open_graph_runner

pytestmark = pytest.mark.integration

QUESTION = "How long do I have to return an item?"
FOLLOW_UP = "And how long do refunds take?"
ANSWER = "Returns are accepted within 30 days [1]."


def comparable_llm_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """llm_calls rows without the values that differ by design: ids and timings."""
    drop = {"id", "conversation_id", "latency_ms"}
    return [{k: v for k, v in row.items() if k not in drop} for row in rows]


def comparable_events(events: list[Any]) -> list[Any]:
    """Events with each message id blanked: the two runs save different rows.

    `intent` is dropped: only the graph classifies, so `answer_turn` never sends it.
    """
    return [
        dataclasses.replace(e, message_id=None) if isinstance(e, DoneEvent) else e
        for e in events
        if not isinstance(e, IntentEvent)
    ]


def comparable_messages(rows: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [(r["role"], r["content"], r["citations"]) for r in rows]


# AC1
async def test_the_graph_gives_the_same_events_rows_and_calls_as_answer_turn(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    graph_runner: GraphRunner,
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    services = chat_services(settings, [ScriptedChatModel(pieces=[ANSWER])])
    direct = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)
    graphed = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    direct_events = [
        e
        async for e in answer_turn(
            turn(direct, two_tenants.a1, QUESTION),
            engine=app_engine,
            settings=settings,
            services=services,
            clock=lambda: NOW,
        )
    ]
    context = turn_context(app_engine, settings, services, graphed, two_tenants.a1)
    graph_events = [
        e async for e in graph_runner.run_turn(graphed, TurnInput(content=QUESTION), context)
    ]

    assert comparable_events(graph_events) == comparable_events(direct_events)
    assert comparable_messages(
        messages_of(owner_conn, two_tenants.a.id, graphed.id)
    ) == comparable_messages(messages_of(owner_conn, two_tenants.a.id, direct.id))
    rows = llm_call_rows(owner_conn, two_tenants.a.id)
    by_conversation = {
        # Phase B adds a classifier call to every graph turn (spec 06 Q1): compare the answers.
        c.id: comparable_llm_rows(
            [r for r in rows if r["conversation_id"] == c.id and r["role"] == "answer"]
        )
        for c in (direct, graphed)
    }
    assert len(by_conversation[direct.id]) == 1
    assert by_conversation[graphed.id] == by_conversation[direct.id]


# AC3
async def test_a_conversation_that_is_not_yours_is_the_same_404_and_leaves_checkpoints_alone(
    app_database_url: SecretStr,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    graph_runner: GraphRunner,
) -> None:
    from supportops.main import create_app

    add_chat_chunks(owner_conn, two_tenants)
    settings = checkpoint_settings(app_database_url)
    services = chat_services(settings, [ScriptedChatModel(pieces=[ANSWER])])
    theirs_same_tenant = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a2)
    theirs_other_tenant = await new_conversation(app_engine, two_tenants.b.id, two_tenants.b1)
    for conversation, user in (
        (theirs_same_tenant, two_tenants.a2),
        (theirs_other_tenant, two_tenants.b1),
    ):
        context = turn_context(app_engine, settings, services, conversation, user)
        async for _ in graph_runner.run_turn(conversation, TurnInput(content=QUESTION), context):
            pass
    ids = [theirs_same_tenant.id, theirs_other_tenant.id, uuid4()]
    before = {i: thread_rows(owner_conn, i) for i in ids}
    assert before[ids[0]]["checkpoints"] > 0, "the victim's thread must have state to protect"

    app = create_app(settings, chat_services=services, clock=lambda: NOW, graph_runner=graph_runner)
    try:
        async with api_client(app) as client:
            use_session(
                client,
                session_token(settings, tenant_id=two_tenants.a.id, user_id=two_tenants.a1.id),
            )
            responses = []
            for conversation_id in ids:
                headers = await csrf_headers(client)
                responses.append(
                    await client.post(
                        f"/chat/{conversation_id}/messages",
                        headers=headers,
                        json={"content": QUESTION},
                    )
                )
    finally:
        await app.state.database.engine.dispose()

    assert [r.status_code for r in responses] == [404, 404, 404]
    assert len({r.text for r in responses}) == 1
    assert {i: thread_rows(owner_conn, i) for i in ids} == before


# AC4
async def test_a_follow_up_after_a_restart_sees_the_earlier_turn(
    app_database_url: SecretStr,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    migrated: None,
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = checkpoint_settings(app_database_url)
    chat = chat_settings()
    first_model = ScriptedChatModel(pieces=[ANSWER])
    second_model = ScriptedChatModel(pieces=["Refunds take five to seven days [1]."])

    engine = build_engine(app_database_url.get_secret_value())
    try:
        conversation = await new_conversation(engine, two_tenants.a.id, two_tenants.a1)
        async with open_graph_runner(settings) as runner:
            assert runner is not None
            services = chat_services(chat, [first_model])
            context = turn_context(engine, chat, services, conversation, two_tenants.a1)
            async for _ in runner.run_turn(conversation, TurnInput(content=QUESTION), context):
                pass
    finally:
        await engine.dispose()

    # Everything above is gone: a new engine, a new pool, a new compiled graph.
    engine = build_engine(app_database_url.get_secret_value())
    try:
        async with open_graph_runner(settings) as runner:
            assert runner is not None
            services = chat_services(chat, [second_model])
            context = turn_context(engine, chat, services, conversation, two_tenants.a1)
            async for _ in runner.run_turn(conversation, TurnInput(content=FOLLOW_UP), context):
                pass
    finally:
        await engine.dispose()

    prompt_text = " ".join(str(m.content) for m in second_model.seen)
    assert QUESTION in prompt_text
    assert ANSWER in prompt_text
    assert FOLLOW_UP in prompt_text


# AC36 (phase A form)
async def test_a_cancelled_turn_leaves_state_and_messages_in_step(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    graph_runner: GraphRunner,
) -> None:
    add_chat_chunks(owner_conn, two_tenants)
    settings = chat_settings()
    sent = asyncio.Event()
    hanging = ScriptedChatModel(pieces=["Returns ", "are "], hang_after=1, sent=sent)
    conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)

    async def first_turn() -> None:
        services = chat_services(settings, [hanging])
        context = turn_context(app_engine, settings, services, conversation, two_tenants.a1)
        async for _ in graph_runner.run_turn(conversation, TurnInput(content=QUESTION), context):
            pass

    task = asyncio.create_task(first_turn())
    await asyncio.wait_for(sent.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    services = chat_services(settings, [ScriptedChatModel(pieces=[ANSWER])])
    context = turn_context(app_engine, settings, services, conversation, two_tenants.a1)
    async for _ in graph_runner.run_turn(conversation, TurnInput(content=FOLLOW_UP), context):
        pass

    state = await graph_runner.graph.aget_state(
        {"configurable": {"thread_id": str(conversation.id)}}
    )
    saved = messages_of(owner_conn, two_tenants.a.id, conversation.id)
    in_state = [(m.type, m.id) for m in state.values["messages"]]
    assert [m.content for m in state.values["messages"] if m.type == "human"] == [
        QUESTION,
        FOLLOW_UP,
    ]
    assert in_state == [
        ("ai" if r["role"] == "assistant" else "human", str(r["id"])) for r in saved
    ]


# AC27 (second half)
async def test_the_pool_is_built_the_way_the_checkpointer_needs(
    graph_runner: GraphRunner,
) -> None:
    from psycopg_pool import AsyncConnectionPool

    pool = graph_runner.pool

    assert pool.kwargs["autocommit"] is True
    assert pool.kwargs["prepare_threshold"] == 0
    assert pool.kwargs["row_factory"] is dict_row
    assert pool._check == AsyncConnectionPool.check_connection
    assert (pool.min_size, pool.max_size) == (2, 4)
    assert isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop)
