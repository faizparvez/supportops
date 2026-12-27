"""Refund rows (spec 06, R19-R21). Writes of `executed` are not here: only
`refunds/service.execute_mock_refund` may do that (R25)."""

from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Approval, Refund

OPEN_STATUSES = ("requested", "approved", "executed")


async def insert_if_no_open(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    conversation_id: UUID,
    order_id: UUID,
    customer_id: UUID,
    amount_cents: int,
    currency: str,
    reason: str,
) -> UUID | None:
    """Insert a `requested` refund unless the order already has an open one; None if it has.

    Why: two requests can pass the policy check at the same moment. The partial unique index
    `uq_refunds_one_open` decides which one wins, and `DO NOTHING` turns the loser's insert into
    a quiet no-row result instead of an error that aborts its transaction. The composite keys
    refuse another tenant's order, conversation or customer.
    """
    statement = (
        insert(Refund)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            order_id=order_id,
            customer_id=customer_id,
            amount_cents=amount_cents,
            currency=currency,
            reason=reason,
            status="requested",
        )
        .on_conflict_do_nothing(
            index_elements=["tenant_id", "order_id"],
            index_where=text("status IN ('requested', 'approved', 'executed')"),
        )
        .returning(Refund.id)
    )
    return (await session.execute(statement)).scalar_one_or_none()


async def open_refunds_for_order(
    session: AsyncSession, tenant_id: UUID, order_id: UUID
) -> list[Refund]:
    """The order's refunds that still count for rule 5, from any conversation (R17)."""
    query = select(Refund).where(
        Refund.tenant_id == tenant_id,
        Refund.order_id == order_id,
        Refund.status.in_(OPEN_STATUSES),
    )
    return list((await session.execute(query)).scalars())


async def find_unfinished_for_order(
    session: AsyncSession, tenant_id: UUID, conversation_id: UUID, order_id: UUID
) -> Refund | None:
    """This conversation's refund of the order whose approval has not been completed, or None.

    Why: it tells `refund_policy` that it is replaying a turn that died after the refund was
    saved, so it must skip the policy (the refund may already be `approved` and fail rule 5
    against itself) and carry on to the approval gate.
    """
    query = (
        select(Refund)
        .join(
            Approval, (Approval.tenant_id == Refund.tenant_id) & (Approval.refund_id == Refund.id)
        )
        .where(
            Refund.tenant_id == tenant_id,
            Refund.conversation_id == conversation_id,
            Refund.order_id == order_id,
            Approval.completed_at.is_(None),
        )
        .order_by(Refund.created_at.desc())
        .limit(1)
    )
    return (await session.execute(query)).scalars().first()


async def get_refund(session: AsyncSession, tenant_id: UUID, refund_id: UUID) -> Refund | None:
    """One refund by id."""
    query = select(Refund).where(Refund.tenant_id == tenant_id, Refund.id == refund_id)
    return (await session.execute(query)).scalars().first()
