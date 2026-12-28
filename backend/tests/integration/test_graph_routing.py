"""The phase B graph: the classifier routes, and every path ends in one saved reply
(spec 06, R6, R9-R12, AC5, AC7, AC9, AC28, AC36).

Only the models are fake: a scripted classifier, a scripted order agent and the usual answer
model, all behind the real pools, tracker and budget. The runner, the checkpointer, the tools
and the database are real.

AC36 patches `escalate.create_or_get_ticket` and `replies.add_message` to stop a turn after
the classifier, so those two names are part of what this file expects of the nodes.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

import psycopg
import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from support.chat import (
    TODAY,
    add_chat_chunks,
    chat_classifier_pool,
    chat_services,
    chat_settings,
    messages_of,
    new_conversation,
)
from support.graph import turn_context
from support.llms import (
    ScriptedChatModel,
    ScriptedSteps,
    details_steps,
    intent_steps,
    llm_call_rows,
    tool_call_message,
)
from support.sse import names as _names  # noqa: F401  (kept for parity with the API tests)
from support.tenants import SeededUser, TwoTenants, set_tenant
from supportops.chat.events import (
    ChatEvent,
    DoneEvent,
    ErrorEvent,
    IntentEvent,
    TokenEvent,
    ToolCallEvent,
)
from supportops.chat.ownership import OwnedConversation
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.graph.nodes.classify import HUMAN_OFFERED_HINT
from supportops.graph.nodes.replies import CAP_MESSAGE, FIXED_REPLY
from supportops.graph.runner import GraphRunner, TurnInput

pytestmark = pytest.mark.integration


def refund_request(order: str | None, reason: str | None) -> dict[str, str | None]:
    return {"order_number": order, "reason": reason}


QUESTION = "How long do I have to return an item?"
ANSWER = "Returns are accepted within 30 days [1]."
ORDER_SUMMARY = "Order VO-10001 has shipped."
UNKNOWN_QUESTION = "Do you sell unicorn saddles?"


class Chat:
    """One customer's conversation, with the scripted models and helpers to read the result."""

    def __init__(
        self,
        engine: AsyncEngine,
        conn: psycopg.Connection,
        runner: GraphRunner,
        world: TwoTenants,
        conversation: OwnedConversation,
        settings: Settings,
        services: ChatServices,
    ) -> None:
        self.engine, self.conn, self.runner = engine, conn, runner
        self.world, self.conversation = world, conversation
        self.settings, self.services = settings, services
        self.user: SeededUser = world.a1

    async def say(self, text: str) -> list[ChatEvent]:
        context = turn_context(
            self.engine, self.settings, self.services, self.conversation, self.user
        )
        return [e async for e in self.runner.run_turn(self.conversation, TurnInput(text), context)]

    def _rows(self, sql: str) -> list[tuple[Any, ...]]:
        with self.conn.transaction():
            set_tenant(self.conn, self.world.a.id)
            return self.conn.execute(sql, (self.world.a.id, self.conversation.id)).fetchall()

    def roles(self) -> list[str]:
        rows = llm_call_rows(
            self.conn,
            self.world.a.id,
            exclude=frozenset({self.world.a.conversation.llm_call_id}),
        )
        return [r["role"] for r in rows if r["conversation_id"] == self.conversation.id]

    def tickets(self) -> list[str]:
        return [
            r[0]
            for r in self._rows(
                "SELECT category FROM tickets WHERE tenant_id = %s AND conversation_id = %s"
            )
        ]

    def tool_rows(self) -> list[tuple[str, str, str]]:
        return [
            (r[0], r[1], r[2])
            for r in self._rows(
                "SELECT tool_name, status, result_summary FROM tool_calls"
                " WHERE tenant_id = %s AND conversation_id = %s ORDER BY created_at, id"
            )
        ]

    def conversation_row(self) -> tuple[str, str | None]:
        [row] = self._rows(
            "SELECT status, intent_last FROM conversations WHERE tenant_id = %s AND id = %s"
        )
        return row[0], row[1]

    def messages(self) -> list[dict[str, Any]]:
        return messages_of(self.conn, self.world.a.id, self.conversation.id)

    def reserved(self) -> int:
        row = self.conn.execute("SELECT coalesce(sum(tokens_reserved), 0) FROM rate_counters")
        value = row.fetchone()
        assert value is not None
        return int(value[0])

    async def state_message_ids(self) -> list[tuple[str, str | None]]:
        state = await self.runner.graph.aget_state(
            {"configurable": {"thread_id": str(self.conversation.id)}}
        )
        return [(m.type, m.id) for m in state.values["messages"]]


MakeChat = Callable[..., Awaitable[Chat]]


@pytest.fixture
async def make_chat(
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    graph_runner: GraphRunner,
) -> MakeChat:
    add_chat_chunks(owner_conn, two_tenants)

    async def build(
        intents: ScriptedSteps,
        *,
        agent: ScriptedSteps | None = None,
        answer: ScriptedChatModel | None = None,
        details: ScriptedSteps | None = None,
        classifier_requests: int = 100,
        **setting_overrides: Any,
    ) -> Chat:
        settings = chat_settings(**setting_overrides)
        services = chat_services(
            settings,
            [answer or ScriptedChatModel(pieces=[ANSWER])],
            classifier=intents,
            classifier_pool=chat_classifier_pool(requests=classifier_requests),
            agent=agent,
            details=details,
        )
        conversation = await new_conversation(app_engine, two_tenants.a.id, two_tenants.a1)
        return Chat(
            app_engine, owner_conn, graph_runner, two_tenants, conversation, settings, services
        )

    return build


def last_reply(chat: Chat) -> dict[str, Any]:
    assistant = [m for m in chat.messages() if m["role"] == "assistant"]
    return assistant[-1]


def done_id(events: list[ChatEvent]) -> UUID:
    [done] = [e for e in events if isinstance(e, DoneEvent)]
    return done.message_id


# ---------------------------------------------------------------------------- AC5: each intent


# AC5
async def test_a_question_goes_to_rag_answer(make_chat: MakeChat) -> None:
    chat = await make_chat(intent_steps("question"))

    events = await chat.say(QUESTION)

    assert chat.roles() == ["classifier", "answer"]
    assert last_reply(chat)["content"] == ANSWER
    assert done_id(events) == last_reply(chat)["id"]
    assert chat.conversation_row() == ("active", "question")
    assert chat.tickets() == [] and chat.tool_rows() == []


# The customer sees the routing: one `intent` event, sent before anything the answer streams
async def test_the_intent_event_comes_first_and_names_the_routing(make_chat: MakeChat) -> None:
    chat = await make_chat(intent_steps("question"))

    events = await chat.say(QUESTION)

    assert [e for e in events if isinstance(e, IntentEvent)] == [IntentEvent(intent="question")]
    assert isinstance(events[0], IntentEvent)
    first_token = next(i for i, e in enumerate(events) if isinstance(e, TokenEvent))
    assert first_token > 0


# AC5, AC6
async def test_an_order_message_goes_through_the_agent_and_a_tool(make_chat: MakeChat) -> None:
    agent = ScriptedSteps(
        tool_call_message("lookup_order", {"order_number": "VO-10001"}),
        AIMessage(content=ORDER_SUMMARY),
    )
    chat = await make_chat(intent_steps("order"), agent=agent)

    events = await chat.say("Where is order VO-10001?")

    assert chat.roles() == ["classifier", "order_agent", "order_agent"]
    assert ToolCallEvent(name="lookup_order", status="ok") in events
    assert [(name, status) for name, status, _ in chat.tool_rows()] == [("lookup_order", "ok")]
    assert last_reply(chat)["content"] == ORDER_SUMMARY
    assert done_id(events) == last_reply(chat)["id"]
    # The tool result reached the model on its second call.
    second_prompt = " ".join(str(m.content) for m in agent.seen[1])
    assert "VO-10001" in second_prompt and "shipped" in second_prompt
    assert chat.conversation_row() == ("active", "order")


# AC5 (phase C: a refund goes to `collect_details`; the details and the policy are in
# test_refund_graph.py. The phase B ticket fallback is gone from the graph.)
async def test_a_refund_request_reaches_the_details_step_and_files_no_ticket(
    make_chat: MakeChat,
) -> None:
    chat = await make_chat(
        intent_steps("refund"), details=details_steps(refund_request(None, None))
    )

    events = await chat.say("I want a refund for VO-10023")

    assert chat.roles() == ["classifier", "collect_details"]
    assert chat.tickets() == []
    assert chat.conversation_row() == ("active", "refund")
    assert "order" in last_reply(chat)["content"].lower()
    assert done_id(events) == last_reply(chat)["id"]


# AC5, AC28
@pytest.mark.parametrize(
    ("intent", "category", "message"),
    [
        ("complaint", "complaint", "This is the third time my parcel is late and I'm furious"),
        ("human", "human_request", "I want to talk to a person"),
    ],
)
async def test_a_complaint_or_a_request_for_a_person_files_one_ticket_and_escalates(
    make_chat: MakeChat, intent: str, category: str, message: str
) -> None:
    chat = await make_chat(intent_steps(intent))

    events = await chat.say(message)

    assert chat.roles() == ["classifier"]
    assert chat.tickets() == [category]
    assert chat.conversation_row() == ("escalated", intent)
    assert [(n, s) for n, s, _ in chat.tool_rows()] == [("create_ticket", "ok")]
    assert ToolCallEvent(name="create_ticket", status="ok") in events
    assert "ticket" in last_reply(chat)["content"].lower()
    assert done_id(events) == last_reply(chat)["id"]


# AC28 (a transcript is built on the server from state: both sides of the conversation)
async def test_the_ticket_transcript_comes_from_state(
    make_chat: MakeChat, owner_conn: psycopg.Connection
) -> None:
    chat = await make_chat(intent_steps("question", "complaint"))
    await chat.say(QUESTION)

    await chat.say("My last parcel was damaged")

    [row] = chat._rows(
        "SELECT transcript FROM tickets WHERE tenant_id = %s AND conversation_id = %s"
    )
    transcript = row[0]
    assert (
        QUESTION in transcript
        and ANSWER in transcript
        and "My last parcel was damaged" in transcript
    )


# AC5, AC28 (accepting the human offer after an abstention)
async def test_yes_after_an_abstention_escalates(make_chat: MakeChat) -> None:
    classifier = intent_steps("question", "human")
    chat = await make_chat(
        classifier, abstain_min_rerank_score=1000.0
    )  # nothing is relevant enough
    await chat.say(UNKNOWN_QUESTION)  # abstains and offers a person

    events = await chat.say("yes please")

    first_prompt, second_prompt = classifier.seen
    assert HUMAN_OFFERED_HINT not in str(first_prompt[0].content)
    assert HUMAN_OFFERED_HINT in str(second_prompt[0].content)  # code told the classifier
    assert chat.tickets() == ["human_request"]
    assert chat.conversation_row() == ("escalated", "human")
    assert done_id(events) == last_reply(chat)["id"]


# AC5 (a greeting costs one call, files nothing and leaves the status alone)
@pytest.mark.parametrize("message", ["hi", "thanks!"])
async def test_small_talk_gets_the_fixed_reply_and_nothing_else(
    make_chat: MakeChat, message: str
) -> None:
    chat = await make_chat(intent_steps("other"))

    events = await chat.say(message)

    assert chat.roles() == ["classifier"]
    assert last_reply(chat)["content"] == FIXED_REPLY
    assert done_id(events) == last_reply(chat)["id"]
    assert chat.tickets() == [] and chat.tool_rows() == []
    assert chat.conversation_row() == ("active", "other")


# ---------------------------------------------------------------------------- AC7: repeats


# AC7, R10
async def test_a_repeated_complaint_keeps_one_ticket_and_the_chat_stays_usable(
    make_chat: MakeChat,
) -> None:
    chat = await make_chat(intent_steps("complaint", "complaint", "question"))
    await chat.say("My order never came")

    await chat.say("My order never came, I said")

    assert chat.tickets() == ["complaint"]
    first, second = chat.tool_rows()
    assert first[:2] == ("create_ticket", "ok") and second[:2] == ("create_ticket", "ok")
    assert "existing ticket" in second[2]
    # An escalated conversation still answers (R10).
    events = await chat.say(QUESTION)
    assert last_reply(chat)["content"] == ANSWER
    assert isinstance(events[-1], DoneEvent)
    assert chat.conversation_row()[0] == "escalated"


# ---------------------------------------------------------------------------- AC9: the cap


# AC9
async def test_an_agent_that_keeps_asking_for_tools_stops_at_four_calls(
    make_chat: MakeChat,
) -> None:
    agent = ScriptedSteps(
        tool_call_message("lookup_order", {"order_number": "VO-10001"}), repeat_last=True
    )
    chat = await make_chat(intent_steps("order"), agent=agent)

    events = await chat.say("Where is VO-10001?")

    assert chat.roles() == ["classifier", "order_agent", "order_agent", "order_agent"]
    assert agent.calls == 3
    assert last_reply(chat)["content"] == CAP_MESSAGE
    assert done_id(events) == last_reply(chat)["id"]
    assert chat.reserved() == 0


# AC9 (a disconnect mid-call gives the reservation back)
async def test_a_disconnect_during_an_agent_call_releases_the_reservation(
    make_chat: MakeChat,
) -> None:
    started = asyncio.Event()
    agent = ScriptedSteps(ScriptedSteps.HANG, started=started)
    chat = await make_chat(intent_steps("order"), agent=agent)

    task = asyncio.create_task(chat.say("Where is VO-10001?"))
    await asyncio.wait_for(started.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert chat.reserved() == 0
    assert chat.roles() == ["classifier", "order_agent"]  # the cancelled call got its row


# AC9
@pytest.mark.parametrize("failure", ["raises", "pool_full"])
async def test_a_classifier_that_cannot_run_ends_the_turn_with_unavailable(
    make_chat: MakeChat, owner_conn: psycopg.Connection, failure: str
) -> None:
    if failure == "raises":
        chat = await make_chat(intent_steps(RuntimeError("provider down"), repeat_last=True))
    else:
        chat = await make_chat(intent_steps("question"), classifier_requests=1)
        owner_conn.execute(
            "INSERT INTO rate_counters (scope, key, window_start, count)"
            " VALUES ('llm_model_day', 'groq:chat-classifier', %s, 1)",
            (TODAY,),
        )

    events = await chat.say(QUESTION)

    errors = [e for e in events if isinstance(e, ErrorEvent)]
    assert [e.code for e in errors] == ["unavailable"]
    assert not any(isinstance(e, DoneEvent) for e in events)
    assert not any(isinstance(e, IntentEvent) for e in events)  # a failed routing shows no step
    assert "answer" not in chat.roles()  # never falls through to rag_answer
    assert chat.tickets() == [] and chat.tool_rows() == []
    assert chat.conversation_row()[0] == "active"
    assert [m["role"] for m in chat.messages()] == ["user"]  # only the question was saved
    assert chat.reserved() == 0


# ---------------------------------------------------------------------------- AC36: cancelled turns


def hang_in(monkeypatch: pytest.MonkeyPatch, target: str) -> asyncio.Event:
    """Replace an async function with one that signals and then never returns."""
    entered = asyncio.Event()

    async def hang(*args: object, **kwargs: object) -> None:
        entered.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(target, hang)
    return entered


# AC36
@pytest.mark.parametrize("path", ["question", "order", "escalate", "other"])
async def test_a_turn_cancelled_after_the_classifier_leaves_state_and_messages_in_step(
    make_chat: MakeChat, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    intents = {"question": "question", "order": "order", "escalate": "complaint", "other": "other"}
    classifier = intent_steps(intents[path], "other")  # the retry turn is small talk
    started = asyncio.Event()
    agent = answer = None
    if path == "question":
        answer = ScriptedChatModel(pieces=["Returns ", "are "], hang_after=1, sent=started)
    elif path == "order":
        agent = ScriptedSteps(ScriptedSteps.HANG, started=started)
    elif path == "escalate":
        started = hang_in(monkeypatch, "supportops.graph.nodes.escalate.create_or_get_ticket")
    else:
        started = hang_in(monkeypatch, "supportops.graph.nodes.replies.add_message")
    chat = await make_chat(classifier, agent=agent, answer=answer)

    task = asyncio.create_task(chat.say(QUESTION))
    await asyncio.wait_for(started.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    monkeypatch.undo()

    await chat.say("thanks")

    saved = chat.messages()
    in_state = await chat.state_message_ids()
    assert in_state == [
        ("ai" if r["role"] == "assistant" else "human", str(r["id"])) for r in saved
    ]
    assert [r["role"] for r in saved] == ["user", "user", "assistant"]
