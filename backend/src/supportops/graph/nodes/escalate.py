"""Hand a conversation to a person: `escalate` and the phase B `refund_fallback` (spec 06, R9, R11).

Both file a ticket. Filing is idempotent on `(conversation, category)`: LangGraph re-runs a node
after a resume and customers repeat themselves, and neither may create a second ticket. The
transcript is built here from graph state, never taken from the model or the request, so a
ticket always shows what was really said.
"""

import logging
import time
from collections.abc import Sequence
from typing import Any

from langchain_core.messages import AnyMessage, HumanMessage
from langgraph.runtime import Runtime

from supportops.chat.events import ERROR_MESSAGES, ErrorEvent, TokenEvent, ToolCallEvent
from supportops.db.repositories.conversations import set_status
from supportops.db.repositories.tickets import create_or_get_ticket
from supportops.db.repositories.tool_calls import record_tool_call
from supportops.db.session import tenant_session
from supportops.graph.context import TurnContext
from supportops.graph.nodes.replies import add_reply, failed_update, reply_update
from supportops.graph.state import ConversationState

logger = logging.getLogger(__name__)

SUMMARY_CHARS = 200

CATEGORY_LABELS = {
    "complaint": "Complaint",
    "human_request": "Customer asked for a person",
    "refund_request": "Refund request",
}


def escalation_text(ticket_id: object) -> str:
    """The fixed reply after a ticket was filed (the reference is the ticket id's first 8)."""
    return (
        f"I've passed this to our support team (ticket {str(ticket_id)[:8]}). "
        "A person will follow up with you. You can keep chatting with me in the meantime."
    )


def refund_fallback_text(ticket_id: object) -> str:
    """The fixed reply while refunds are not automated: the request goes to a person."""
    return (
        f"I've passed your refund request to our support team (ticket {str(ticket_id)[:8]}). "
        "A person will review it and follow up with you."
    )


def build_transcript(messages: Sequence[AnyMessage]) -> str:
    """The conversation as plain text, one line per message, from state (not from the model)."""
    lines = []
    for message in messages:
        speaker = "Customer" if isinstance(message, HumanMessage) else "Assistant"
        lines.append(f"{speaker}: {message.content}")
    return "\n".join(lines)


def build_summary(category: str, messages: Sequence[AnyMessage]) -> str:
    """A one-line summary: the category and the customer's newest message, cut to fit."""
    newest = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)
    detail = str(newest.content)[:SUMMARY_CHARS] if newest is not None else ""
    return f"{CATEGORY_LABELS[category]}: {detail}"


async def _file_ticket(
    state: ConversationState,
    runtime: Runtime[TurnContext],
    *,
    category: str,
    escalate: bool,
    text_for: Any,
) -> dict[str, Any]:
    """File (or find) the ticket, log it, maybe escalate, and save the reply in one transaction."""
    context = runtime.context
    conversation = context.conversation
    messages = state["messages"]
    started = time.perf_counter()
    try:
        async with tenant_session(context.engine, conversation.tenant_id) as session:
            ticket, created = await create_or_get_ticket(
                session,
                conversation.tenant_id,
                conversation_id=conversation.id,
                customer_id=conversation.customer_id,
                category=category,
                summary=build_summary(category, messages),
                transcript=build_transcript(messages),
            )
            await record_tool_call(
                session,
                conversation.tenant_id,
                conversation_id=conversation.id,
                tool_name="create_ticket",
                args={"category": category},
                result_summary=(
                    f"created ticket {ticket.id}" if created else f"existing ticket {ticket.id}"
                ),
                status="ok",
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
            if escalate:
                await set_status(session, conversation.tenant_id, conversation.id, "escalated")
            text = text_for(ticket.id)
            message_id = await add_reply(session, context, text)
    except Exception:
        logger.exception("Filing a ticket failed")
        runtime.stream_writer(ErrorEvent(code="internal", message=ERROR_MESSAGES["internal"]))
        return failed_update()
    runtime.stream_writer(ToolCallEvent(name="create_ticket", status="ok"))
    runtime.stream_writer(TokenEvent(text=text))
    # A person was offered and is on the way, so "yes" next turn is not an answer to an offer.
    return {**reply_update(message_id, text), "pending_action": None}


async def escalate(state: ConversationState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    """A complaint, or a request for a person: file a ticket and mark the conversation escalated."""
    category = "human_request" if state.get("intent") == "human" else "complaint"
    return await _file_ticket(
        state, runtime, category=category, escalate=True, text_for=escalation_text
    )


async def refund_fallback(
    state: ConversationState, runtime: Runtime[TurnContext]
) -> dict[str, Any]:
    """Phase B only: until refunds exist, a refund request is a ticket and the status stays."""
    return await _file_ticket(
        state,
        runtime,
        category="refund_request",
        escalate=False,
        text_for=refund_fallback_text,
    )
