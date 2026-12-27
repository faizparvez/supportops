"""Approvals: the human decision on a refund (spec 06, R20, R24-R27)."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from supportops.db.models import Approval, Order, Refund

QUEUE_LIMIT = 50


async def insert_approval(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    conversation_id: UUID,
    refund_id: UUID,
    policy_result: dict[str, object],
    prior_status: str,
) -> Approval:
    """Add the `pending` approval of a refund, or return the one it already has.

    `UNIQUE (refund_id)` makes a replayed insert a read. The composite keys refuse another
    tenant's refund or conversation.
    """
    statement = (
        insert(Approval)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            refund_id=refund_id,
            policy_result=policy_result,
            prior_status=prior_status,
        )
        .on_conflict_do_nothing(index_elements=["refund_id"])
        .returning(Approval)
    )
    created = (await session.execute(statement)).scalar_one_or_none()
    if created is not None:
        return created
    existing = await get_for_refund(session, tenant_id, refund_id)
    if existing is None:
        raise RuntimeError("an approval insert conflicted but the approval cannot be read")
    return existing


async def get_for_refund(
    session: AsyncSession, tenant_id: UUID, refund_id: UUID
) -> Approval | None:
    """The refund's approval, or None."""
    query = select(Approval).where(Approval.tenant_id == tenant_id, Approval.refund_id == refund_id)
    return (await session.execute(query)).scalars().first()


async def load_with_refund(
    session: AsyncSession, tenant_id: UUID, approval_id: UUID
) -> tuple[Approval, Refund] | None:
    """An approval and its refund in one read: what a decision and the executor trust."""
    query = (
        select(Approval, Refund)
        .join(Refund, (Refund.tenant_id == Approval.tenant_id) & (Refund.id == Approval.refund_id))
        .where(Approval.tenant_id == tenant_id, Approval.id == approval_id)
    )
    row = (await session.execute(query)).first()
    return (row[0], row[1]) if row else None


async def list_open(
    session: AsyncSession, tenant_id: UUID, *, customer_id: UUID | None = None
) -> list[tuple[Approval, Refund, Order]]:
    """The admin queue: approvals not yet completed, newest first, at most 50 (R33).

    Each row comes with its refund and the order (items loaded), so the page needs one query
    rather than one per row. `customer_id` narrows it to one customer's refunds, for the demo
    admin's scope (R30).
    """
    query = (
        select(Approval, Refund, Order)
        .join(Refund, (Refund.tenant_id == Approval.tenant_id) & (Refund.id == Approval.refund_id))
        .join(Order, (Order.tenant_id == Refund.tenant_id) & (Order.id == Refund.order_id))
        .options(selectinload(Order.items))
        .where(Approval.tenant_id == tenant_id, Approval.completed_at.is_(None))
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(QUEUE_LIMIT)
    )
    if customer_id is not None:
        query = query.where(Refund.customer_id == customer_id)
    return [(row[0], row[1], row[2]) for row in (await session.execute(query)).all()]


async def decide(
    session: AsyncSession,
    tenant_id: UUID,
    approval_id: UUID,
    *,
    status: str,
    decided_by: UUID,
    reason: str,
    now: datetime,
) -> bool:
    """Record the decision once: True if this call made it, False if one already exists.

    `WHERE status = 'pending'` is the atomic part: of two admins deciding at once, the database
    lets one UPDATE match. The refund moves `requested` to `approved` or `rejected` in the same
    transaction.
    """
    decided = await session.execute(
        update(Approval)
        .where(
            Approval.tenant_id == tenant_id,
            Approval.id == approval_id,
            Approval.status == "pending",
        )
        .values(status=status, decided_by=decided_by, decided_at=now, decision_reason=reason)
        .returning(Approval.refund_id)
    )
    refund_id = decided.scalar_one_or_none()
    if refund_id is None:
        return False
    await session.execute(
        update(Refund)
        .where(Refund.tenant_id == tenant_id, Refund.id == refund_id, Refund.status == "requested")
        .values(status=status, updated_at=now)
    )
    return True


async def complete(
    session: AsyncSession, tenant_id: UUID, approval_id: UUID, *, outcome_message_id: UUID
) -> Approval | None:
    """Mark the approval's outcome as delivered, once: the row, or None if already completed.

    Why: this is the replay guard of `notify_outcome`. Only the call that gets a row back saves
    the outcome message, so a re-run never says it twice.
    """
    statement = (
        update(Approval)
        .where(
            Approval.tenant_id == tenant_id,
            Approval.id == approval_id,
            Approval.completed_at.is_(None),
            Approval.status != "pending",
        )
        .values(completed_at=func.now(), outcome_message_id=outcome_message_id)
        .returning(Approval)
    )
    return (await session.execute(statement)).scalar_one_or_none()
