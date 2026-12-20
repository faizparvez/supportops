"""Write the sample data. Safe to run again: it refreshes dates and adds no duplicates (R25)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from supportops.auth.passwords import hash_password
from supportops.db.models import Order, OrderItem, Tenant, User
from supportops.db.session import set_tenant, transaction
from supportops.demo.constants import SEEDED_AT
from supportops.seed.data import TENANTS, SampleOrder, SampleTenant

CURRENCY = "USD"


async def seed(engine: AsyncEngine, *, admin_password: str, now: datetime) -> None:
    """Create or refresh every sample tenant, one transaction each. Needs the owner role."""
    password_hash = await hash_password(admin_password)
    for tenant in TENANTS:
        async with transaction(engine) as session:
            await _seed_tenant(session, tenant, password_hash, now)


async def _seed_tenant(
    session: AsyncSession, tenant: SampleTenant, password_hash: str, now: datetime
) -> None:
    new_tenant = insert(Tenant).values(
        id=tenant.id,
        name=tenant.name,
        slug=tenant.slug,
        settings={SEEDED_AT: now.isoformat()},
    )
    await session.execute(
        new_tenant.on_conflict_do_update(
            index_elements=[Tenant.id],
            set_={
                "name": new_tenant.excluded.name,
                "slug": new_tenant.excluded.slug,
                # || merges, so settings written by anything else survive a reseed.
                "settings": Tenant.settings.op("||")(new_tenant.excluded.settings),
            },
        )
    )
    # Forced RLS applies to the owner role as well (R6, R11).
    await set_tenant(session, tenant.id)

    user_ids = [tenant.user_id(user) for user in tenant.users]
    new_users = insert(User).values(
        [
            {
                "id": user_id,
                "tenant_id": tenant.id,
                "email": user.email,
                "role": user.role,
                "is_demo": user.is_demo,
                "can_upload": user.can_upload,
                "password_hash": password_hash if user.has_password else None,
            }
            for user_id, user in zip(user_ids, tenant.users, strict=True)
        ]
    )
    changing = ("email", "role", "is_demo", "can_upload", "password_hash")
    await session.execute(
        new_users.on_conflict_do_update(
            index_elements=[User.id],
            set_={column: new_users.excluded[column] for column in changing},
        )
    )

    # Only the seeded users' orders: demo customers own their copies. Items go by cascade.
    await session.execute(
        delete(Order).where(Order.tenant_id == tenant.id, Order.customer_id.in_(user_ids))
    )
    for user_id, user in zip(user_ids, tenant.users, strict=True):
        session.add_all(_order_row(tenant, user_id, order) for order in user.orders(now))


def _order_row(tenant: SampleTenant, customer_id: UUID, order: SampleOrder) -> Order:
    return Order(
        tenant_id=tenant.id,
        customer_id=customer_id,
        order_number=order.order_number,
        status=order.status,
        placed_at=order.placed_at,
        delivered_at=order.delivered_at,
        total_cents=order.total_cents,
        currency=CURRENCY,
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
            for item in order.items
        ],
    )
