"""A customer's orders.

Every function also takes the customer ID. RLS separates tenants but not two customers of one
tenant, so this filter is the only thing between them (R13).
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from supportops.db.models import Order, OrderItem


async def list_orders(session: AsyncSession, tenant_id: UUID, customer_id: UUID) -> list[Order]:
    """Return the customer's orders with their items loaded, newest first."""
    query = (
        select(Order)
        .where(Order.tenant_id == tenant_id, Order.customer_id == customer_id)
        .options(selectinload(Order.items))
        .order_by(Order.placed_at.desc(), Order.order_number.desc())
    )
    return list((await session.execute(query)).scalars())


async def copy_orders(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    source_customer_id: UUID,
    customer_id: UUID,
    shift: timedelta,
) -> int:
    """Give a demo customer their own copy of the sample orders, and return how many (R26, R27).

    Order numbers stay the same, so the demo script works for everyone. Dates move by `shift`,
    so "delivered 5 days ago" is still true on the day of the visit.
    """
    samples = await list_orders(session, tenant_id, source_customer_id)
    for sample in samples:
        session.add(
            Order(
                tenant_id=tenant_id,
                customer_id=customer_id,
                order_number=sample.order_number,
                status=sample.status,
                placed_at=sample.placed_at + shift,
                delivered_at=sample.delivered_at + shift if sample.delivered_at else None,
                total_cents=sample.total_cents,
                currency=sample.currency,
                # The relationship fills in each item's tenant_id and order_id.
                items=[
                    OrderItem(
                        sku=item.sku,
                        name=item.name,
                        size=item.size,
                        qty=item.qty,
                        price_cents=item.price_cents,
                        final_sale=item.final_sale,
                    )
                    for item in sample.items
                ],
            )
        )
    await session.flush()
    return len(samples)
