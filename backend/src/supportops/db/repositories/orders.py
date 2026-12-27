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


async def list_orders(
    session: AsyncSession,
    tenant_id: UUID,
    customer_id: UUID,
    *,
    status: str | None = None,
    limit: int | None = None,
) -> list[Order]:
    """Return the customer's orders with their items loaded, newest first.

    `status` and `limit` serve the chat's `list_orders` tool; the orders page passes neither.
    """
    query = (
        select(Order)
        .where(Order.tenant_id == tenant_id, Order.customer_id == customer_id)
        .options(selectinload(Order.items))
        .order_by(Order.placed_at.desc(), Order.order_number.desc())
    )
    if status is not None:
        query = query.where(Order.status == status)
    if limit is not None:
        query = query.limit(limit)
    return list((await session.execute(query)).scalars())


async def get_order_by_number(
    session: AsyncSession, tenant_id: UUID, customer_id: UUID, order_number: str
) -> Order | None:
    """One of the customer's orders by its number, or None.

    Order numbers repeat across customers and tenants (every demo customer has VO-10023), so the
    customer filter is what makes this lookup safe, and the same None covers "no such order",
    "someone else's order" and "another tenant's order" (R8).
    """
    query = (
        select(Order)
        .where(
            Order.tenant_id == tenant_id,
            Order.customer_id == customer_id,
            Order.order_number == order_number,
        )
        .options(selectinload(Order.items))
    )
    return (await session.execute(query)).scalars().first()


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


async def get_order(
    session: AsyncSession, tenant_id: UUID, customer_id: UUID, order_id: UUID
) -> Order | None:
    """One of the customer's orders by id, or None.

    For code that already holds an order id from a row it trusts (a refund), when it needs the
    order number and currency for a message. The customer filter applies here too (R13).
    """
    query = (
        select(Order)
        .where(Order.tenant_id == tenant_id, Order.customer_id == customer_id, Order.id == order_id)
        .options(selectinload(Order.items))
    )
    return (await session.execute(query)).scalars().first()
