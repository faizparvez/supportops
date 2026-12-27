"""The messages of a conversation (spec 04, R3, R35, R37)."""

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Message

# History sent to the model: never system events (M4+).
CHAT_ROLES = ("user", "assistant")


async def add_message(
    session: AsyncSession,
    tenant_id: UUID,
    conversation_id: UUID,
    *,
    role: str,
    content: str,
    citations: list[dict[str, Any]] | None = None,
    latency_ms: int | None = None,
    message_id: UUID | None = None,
) -> Message:
    """Save one message. The composite key refuses another tenant's conversation.

    `message_id` is for the one caller that must know the id before the insert: the refund
    outcome, whose id is written to the approval row in the same transaction.
    """
    statement = (
        insert(Message)
        .values(
            id=message_id or uuid4(),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            role=role,
            content=content,
            citations=citations or [],
            latency_ms=latency_ms,
        )
        .returning(Message)
    )
    return (await session.execute(statement)).scalar_one()


async def recent_messages(
    session: AsyncSession, tenant_id: UUID, conversation_id: UUID, *, limit: int
) -> list[Message]:
    """The newest `limit` user and assistant messages, oldest first: the prompt's history (R35)."""
    query = (
        select(Message)
        .where(
            Message.tenant_id == tenant_id,
            Message.conversation_id == conversation_id,
            Message.role.in_(CHAT_ROLES),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(limit)
    )
    newest_first = list((await session.execute(query)).scalars())
    return newest_first[::-1]


async def list_messages(
    session: AsyncSession, tenant_id: UUID, conversation_id: UUID
) -> list[Message]:
    """Every user and assistant message of a conversation, oldest first: the page's history.

    A conversation is capped by the chat's own limits, so no paging is needed yet (R14).
    """
    query = (
        select(Message)
        .where(
            Message.tenant_id == tenant_id,
            Message.conversation_id == conversation_id,
            Message.role.in_(CHAT_ROLES),
        )
        .order_by(Message.created_at, Message.id)
    )
    return list((await session.execute(query)).scalars())


async def get_message(
    session: AsyncSession, tenant_id: UUID, conversation_id: UUID, message_id: UUID
) -> Message | None:
    """One message of a conversation by id, or None.

    Used to show an outcome that was already saved by an earlier run of `notify_outcome`.
    """
    query = select(Message).where(
        Message.tenant_id == tenant_id,
        Message.conversation_id == conversation_id,
        Message.id == message_id,
    )
    return (await session.execute(query)).scalars().first()
