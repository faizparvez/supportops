"""Support tickets: a human follow-up request, one per conversation and category (spec 06, R9)."""

from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Ticket


async def create_or_get_ticket(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    conversation_id: UUID,
    customer_id: UUID,
    category: str,
    summary: str,
    transcript: str,
) -> tuple[Ticket, bool]:
    """File a ticket, or return the one this conversation already has for the category.

    Why: LangGraph re-runs a node after a resume, and a customer can repeat a complaint. The
    unique key `(tenant_id, conversation_id, category)` makes the second call a read, not a
    second ticket. Returns `(ticket, created)`. The composite keys refuse another tenant's
    conversation or customer.
    """
    statement = (
        insert(Ticket)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            customer_id=customer_id,
            category=category,
            summary=summary,
            transcript=transcript,
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "conversation_id", "category"])
        .returning(Ticket)
    )
    created = (await session.execute(statement)).scalar_one_or_none()
    if created is not None:
        return created, True
    # A conflict inserts nothing and returns no row. If another transaction holds the winning
    # insert, DO NOTHING waited for it, so this read sees it.
    query = select(Ticket).where(
        Ticket.tenant_id == tenant_id,
        Ticket.conversation_id == conversation_id,
        Ticket.category == category,
    )
    return (await session.execute(query)).scalar_one(), False
