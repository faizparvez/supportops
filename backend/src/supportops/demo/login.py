"""Find or create the user behind a one-click demo session (R26-R30)."""

import math
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from supportops.auth.scope import is_usable_demo_customer
from supportops.db.models import Tenant, User
from supportops.db.repositories.orders import copy_orders
from supportops.db.repositories.tenants import get_tenant_by_slug
from supportops.db.repositories.users import (
    create_demo_customer,
    get_user,
    get_user_by_email,
    recent_demo_signups,
)
from supportops.db.session import set_tenant, tenant_session, transaction
from supportops.demo.constants import (
    CAP_WINDOW,
    DEMO_ADMIN_EMAIL,
    DEMO_LIFETIME,
    SAMPLE_CUSTOMER_EMAIL,
    SEEDED_AT,
    VELOURA_SLUG,
)


class SeedDataMissing(Exception):
    """The sample tenant, users or orders aren't there: run `python -m supportops.seed`."""


class DemoCapReached(Exception):
    """This IP has used up its demo customers; `retry_after` is in seconds."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("demo cap reached")
        self.retry_after = retry_after


async def create_demo_session_user(
    engine: AsyncEngine, *, ip_hash: str, cap: int, now: datetime
) -> tuple[Tenant, User]:
    """Create a demo customer with their own copy of the sample orders, or nothing at all.

    One transaction, so any exception leaves no rows behind (R26).
    """
    async with transaction(engine) as session:
        tenant = await _enter_veloura(session)
        seeded_at = tenant.settings.get(SEEDED_AT)
        sample = await get_user_by_email(session, tenant.id, SAMPLE_CUSTOMER_EMAIL)
        if seeded_at is None or sample is None:
            raise SeedDataMissing

        await _enforce_cap(session, tenant, ip_hash=ip_hash, cap=cap, now=now)

        user = await create_demo_customer(
            session, tenant.id, ip_hash=ip_hash, now=now, expires_at=now + DEMO_LIFETIME
        )
        copied = await copy_orders(
            session,
            tenant.id,
            source_customer_id=sample.id,
            customer_id=user.id,
            shift=now - datetime.fromisoformat(seeded_at),
        )
        if copied == 0:
            raise SeedDataMissing
    return tenant, user


async def get_demo_admin(engine: AsyncEngine) -> tuple[Tenant, User]:
    """Find the seeded demo admin. Every visitor shares it, because it can't change anything."""
    async with transaction(engine) as session:
        tenant = await _enter_veloura(session)
        admin = await get_user_by_email(session, tenant.id, DEMO_ADMIN_EMAIL)
    if admin is None:
        raise SeedDataMissing
    return tenant, admin


async def find_live_demo_customer(
    engine: AsyncEngine, tenant_id: UUID, customer_id: UUID, now: datetime
) -> User | None:
    """The demo customer with this id if they still exist and haven't expired, else None.

    Why: a demo admin's scope names a customer, and that name is only trusted while the
    customer is live (R30, AC38).
    """
    async with tenant_session(engine, tenant_id) as session:
        customer = await get_user(session, tenant_id, customer_id)
    return customer if is_usable_demo_customer(customer, now) else None


async def _enter_veloura(session: AsyncSession) -> Tenant:
    """There is no signed-in user yet, so the tenant comes from the tenants table (R11)."""
    tenant = await get_tenant_by_slug(session, VELOURA_SLUG)
    if tenant is None:
        raise SeedDataMissing
    await set_tenant(session, tenant.id)
    return tenant


async def _enforce_cap(
    session: AsyncSession, tenant: Tenant, *, ip_hash: str, cap: int, now: datetime
) -> None:
    # Requests from one IP wait here until the one before commits, then count its row too.
    # Without this, simultaneous requests would all count zero. Released at commit or rollback.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:ip_hash, 0))"), {"ip_hash": ip_hash}
    )
    signups = await recent_demo_signups(
        session, tenant.id, ip_hash=ip_hash, since=now - CAP_WINDOW, limit=cap
    )
    if len(signups) >= cap:
        # Newest first, so the last one is the next to drop out of the window.
        wait = signups[-1] + CAP_WINDOW - now
        raise DemoCapReached(retry_after=max(1, math.ceil(wait.total_seconds())))
