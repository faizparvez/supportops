"""Database transactions, with the tenant that row-level security checks every row against.

This is the only module that sets `app.tenant_id` (a test enforces it).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession


async def set_tenant(session: AsyncSession, tenant_id: UUID) -> None:
    """Choose whose rows this transaction may touch.

    The `true` makes it local to the transaction. Connections are pooled, so a session-level
    value would still be there for the next request, which may belong to another tenant (R12).
    """
    await session.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": str(tenant_id)}
    )


@asynccontextmanager
async def transaction(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """One transaction with no tenant set, so RLS tables look empty until set_tenant().

    Only for code that must find the tenant first, such as login (R11). Commits on success and
    rolls back on any exception.
    """
    # expire_on_commit=False: rows stay readable after the commit, when routes build responses.
    async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
        yield session


@asynccontextmanager
async def tenant_session(engine: AsyncEngine, tenant_id: UUID) -> AsyncIterator[AsyncSession]:
    """One transaction for one tenant: the normal way to reach tenant data (R10)."""
    async with transaction(engine) as session:
        await set_tenant(session, tenant_id)
        yield session
