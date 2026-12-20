"""Tenant lookups. No tenant filter here: this is how a tenant is found in the first place."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Tenant


async def get_tenant_by_slug(session: AsyncSession, slug: str) -> Tenant | None:
    """Find the tenant a visitor is logging in to, before any tenant can be set."""
    return (await session.execute(select(Tenant).where(Tenant.slug == slug))).scalar_one_or_none()


async def get_tenant(session: AsyncSession, tenant_id: UUID) -> Tenant | None:
    """Load the signed-in user's tenant, e.g. to show its name."""
    return (
        await session.execute(select(Tenant).where(Tenant.id == tenant_id))
    ).scalar_one_or_none()


async def list_tenant_ids(session: AsyncSession) -> list[UUID]:
    """List every tenant, so background work can run one transaction for each (R33)."""
    return list((await session.execute(select(Tenant.id).order_by(Tenant.slug))).scalars())
