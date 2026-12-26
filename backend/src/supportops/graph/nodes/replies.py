"""Replies that need no model: the fixed small-talk answer and the call-cap message
(spec 06, R6, R12), plus the helper every non-streaming node uses to say something.

Every node that speaks does the same three things, so they live here once: save the assistant
message (its id becomes the id of the matching `AIMessage` in state, so the checkpoint and the
`messages` table never disagree), show the text to the client, and tell the runner which
message ended the turn.
"""

import logging
import time
from typing import Any
from uuid import UUID

from langchain_core.messages import AIMessage
from langgraph.runtime import Runtime
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.chat.events import ERROR_MESSAGES, ErrorEvent, TokenEvent
from supportops.db.repositories.conversations import touch_conversation
from supportops.db.repositories.messages import add_message
from supportops.db.session import tenant_session
from supportops.graph.context import TurnContext
from supportops.graph.state import ConversationState, Reply

logger = logging.getLogger(__name__)

FIXED_REPLY = (
    "Hello! I can answer questions about our policies, look up your orders, or pass your "
    "request to our team. What can I help you with?"
)
CAP_MESSAGE = (
    "I couldn't finish that in one go. Please try again, or ask me to connect you with a person."
)


async def add_reply(session: AsyncSession, context: TurnContext, text: str) -> UUID:
    """Add the assistant message and touch the conversation inside a transaction the caller owns.

    For nodes that must save the reply together with something else (a ticket, a status), so a
    failure leaves neither behind.
    """
    conversation = context.conversation
    message = await add_message(
        session,
        conversation.tenant_id,
        conversation.id,
        role="assistant",
        content=text,
        latency_ms=int((time.perf_counter() - context.started) * 1000),
    )
    await touch_conversation(session, conversation.tenant_id, conversation.id)
    return message.id


async def save_reply(context: TurnContext, text: str) -> UUID:
    """Save one assistant message and touch the conversation, in one transaction."""
    async with tenant_session(context.engine, context.conversation.tenant_id) as session:
        return await add_reply(session, context, text)


def reply_update(message_id: UUID, text: str, *, human_offered: bool = False) -> dict[str, Any]:
    """The state a speaking node returns: the message (same id as its row) and the reply."""
    return {
        "messages": [AIMessage(id=str(message_id), content=text)],
        "human_offered": human_offered,
        "reply": Reply(message_id=str(message_id), abstained=False, reason=None, failed=False),
    }


def failed_update() -> dict[str, Any]:
    """The state after an `error` event: the runner then sends no `done`."""
    return {"reply": Reply(message_id="", abstained=False, reason=None, failed=True)}


async def speak(
    runtime: Runtime[TurnContext], text: str, *, human_offered: bool = False
) -> dict[str, Any]:
    """Save `text` as the assistant's reply, show it to the client and return the state update."""
    try:
        message_id = await save_reply(runtime.context, text)
    except Exception:
        logger.exception("Saving a reply failed")
        runtime.stream_writer(ErrorEvent(code="internal", message=ERROR_MESSAGES["internal"]))
        return failed_update()
    runtime.stream_writer(TokenEvent(text=text))
    return reply_update(message_id, text, human_offered=human_offered)


async def fixed_reply(state: ConversationState, runtime: Runtime[TurnContext]) -> dict[str, Any]:
    """Answer small talk with a fixed message: no ticket, no tool, the status stays as it was."""
    return await speak(runtime, FIXED_REPLY)
