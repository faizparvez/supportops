"""The tenant set for one transaction never reaches the next one (AC5, R10, R12)."""

from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from support.leaks import LeakCounter
from support.tenants import TwoTenants
from supportops.db.session import tenant_session, transaction

pytestmark = pytest.mark.integration


@pytest.fixture
async def one_connection(app_database_url: SecretStr, migrated: None) -> AsyncIterator[AsyncEngine]:
    """A pool of exactly one connection, so the second transaction must reuse the first's."""
    engine = create_async_engine(app_database_url.get_secret_value(), pool_size=1, max_overflow=0)
    yield engine
    await engine.dispose()


async def backend_pid(session: AsyncSession) -> int:
    return (await session.execute(text("SELECT pg_backend_pid()"))).scalar_one()


async def order_ids(session: AsyncSession) -> set[UUID]:
    return set((await session.execute(text("SELECT id FROM orders"))).scalars())


# AC5
async def test_tenant_does_not_survive_on_a_reused_connection(
    one_connection: AsyncEngine, two_tenants: TwoTenants, leak_counter: LeakCounter
) -> None:
    async with tenant_session(one_connection, two_tenants.a.id) as session:
        first_pid = await backend_pid(session)
        assert await order_ids(session) == two_tenants.a.ids("orders")

    async with transaction(one_connection) as session:
        assert await backend_pid(session) == first_pid, "the pool must reuse the connection"
        seen = await order_ids(session)  # also proves the leftover '' raises no uuid cast error

    everything = two_tenants.a.ids("orders") | two_tenants.b.ids("orders")
    assert leak_counter.record("reused connection, no tenant", seen, everything) == 0
    assert seen == set()


# AC5 (R12: also after an error, when the connection goes back to the pool by rollback)
async def test_tenant_does_not_survive_a_rollback(
    one_connection: AsyncEngine, two_tenants: TwoTenants, leak_counter: LeakCounter
) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        async with tenant_session(one_connection, two_tenants.a.id) as session:
            await session.execute(text("DELETE FROM orders"))
            raise RuntimeError("boom")

    async with tenant_session(one_connection, two_tenants.b.id) as session:
        seen = await order_ids(session)
    assert (
        leak_counter.record("reused connection, next tenant", seen, two_tenants.a.ids("orders"))
        == 0
    )
    assert seen == two_tenants.b.ids("orders")

    async with tenant_session(one_connection, two_tenants.a.id) as session:
        assert await order_ids(session) == two_tenants.a.ids("orders"), "the delete rolled back"
