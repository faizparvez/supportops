"""A customer's conversations (spec 04, R2, R38).

The tenant and customer always come from the session's Principal, never from a request body.
"""

from uuid import UUID, uuid4

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Conversation


async def count_conversations(session: AsyncSession, tenant_id: UUID, *, customer_id: UUID) -> int:
    """How many conversations a customer has, for the per-customer cap (author addition D4)."""
    query = select(func.count()).where(
        Conversation.tenant_id == tenant_id, Conversation.customer_id == customer_id
    )
    return (await session.execute(query)).scalar_one()


async def create_conversation(
    session: AsyncSession, tenant_id: UUID, *, customer_id: UUID
) -> Conversation:
    """Start an active conversation. The composite key refuses another tenant's customer."""
    statement = (
        insert(Conversation)
        .values(id=uuid4(), tenant_id=tenant_id, customer_id=customer_id, status="active")
        .returning(Conversation)
    )
    return (await session.execute(statement)).scalar_one()


async def get_conversation(
    session: AsyncSession, tenant_id: UUID, conversation_id: UUID
) -> Conversation | None:
    """Load one conversation of this tenant. Callers check the customer (chat/ownership.py)."""
    query = select(Conversation).where(
        Conversation.tenant_id == tenant_id, Conversation.id == conversation_id
    )
    return (await session.execute(query)).scalar_one_or_none()


async def touch_conversation(session: AsyncSession, tenant_id: UUID, conversation_id: UUID) -> None:
    """Mark the conversation as just used, in the same transaction as the saved answer."""
    await session.execute(
        update(Conversation)
        .where(Conversation.tenant_id == tenant_id, Conversation.id == conversation_id)
        .values(updated_at=func.now())
    )
