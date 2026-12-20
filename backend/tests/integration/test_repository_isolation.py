"""Every repository function, aimed at another tenant (AC7 with RLS, AC8 without it).

Each probe calls one function with tenant B's customer IDs, or with a value both tenants share
(email, IP hash), and returns the IDs it could reach. Changes to tenant B's rows are found by
comparing a full snapshot from before and after.

To cover a new function, add a probe to PROBES. The coverage test fails until you do.
"""

import importlib
import inspect
import pkgutil
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from support.leaks import LeakCounter
from support.tenants import SHARED_EMAIL, SHARED_IP_HASH, TwoTenants, snapshot
from supportops.db import repositories
from supportops.db.repositories import tenants, users
from supportops.db.session import tenant_session, transaction

pytestmark = pytest.mark.integration

Probe = Callable[[AsyncSession, TwoTenants, UUID], Awaitable[set[UUID]]]

# These find the tenant itself, before any is set, so they have no tenant filter by design (R7).
TENANT_LOOKUPS = {"tenants.get_tenant_by_slug", "tenants.get_tenant", "tenants.list_tenant_ids"}


def orders_module() -> Any:
    """Imported on use, so a problem in it can't stop the `users` probes from running."""
    return importlib.import_module("supportops.db.repositories.orders")


async def probe_get_user(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    user = await users.get_user(session, tenant_id, world.b1.id)
    return {user.id} if user else set()


async def probe_get_user_by_email(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    user = await users.get_user_by_email(session, tenant_id, SHARED_EMAIL)
    return {user.id} if user else set()


async def probe_create_demo_customer(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    user = await users.create_demo_customer(
        session,
        tenant_id,
        ip_hash=SHARED_IP_HASH,
        now=world.now,
        expires_at=world.now + timedelta(hours=24),
    )
    return {user.id}


async def probe_recent_demo_signups(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    times = await users.recent_demo_signups(
        session,
        tenant_id,
        ip_hash=SHARED_IP_HASH,
        since=world.now - timedelta(hours=1),
        limit=10,
    )
    by_time = {t.expired_demo.created_at: t.expired_demo.id for t in (world.a, world.b)}
    return {by_time[time] for time in times}


async def probe_delete_expired_demo_users(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    await users.delete_expired_demo_users(session, tenant_id, now=world.now)
    return set()  # deletions show up in the snapshot


async def probe_list_orders(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    orders = await orders_module().list_orders(session, tenant_id, world.b1.id)
    return {row.id for order in orders for row in (order, *order.items)}


async def probe_copy_orders(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    copied = await orders_module().copy_orders(
        session,
        tenant_id,
        source_customer_id=world.b1.id,
        customer_id=world.a1.id,
        shift=timedelta(0),
    )
    # Copies get new IDs, so a leak shows as a count: report the source orders as reached.
    return {order.id for order in world.b1.orders} if copied else set()


PROBES: dict[str, Probe] = {
    "users.get_user": probe_get_user,
    "users.get_user_by_email": probe_get_user_by_email,
    "users.create_demo_customer": probe_create_demo_customer,
    "users.recent_demo_signups": probe_recent_demo_signups,
    "users.delete_expired_demo_users": probe_delete_expired_demo_users,
    "orders.list_orders": probe_list_orders,
    "orders.copy_orders": probe_copy_orders,
}
each_probe = pytest.mark.parametrize("name", sorted(PROBES))


def repository_functions() -> dict[str, Callable[..., Any]]:
    """Public functions defined in any module of db/repositories, found by inspection."""
    found: dict[str, Callable[..., Any]] = {}
    for info in pkgutil.iter_modules(repositories.__path__):
        module = importlib.import_module(f"{repositories.__name__}.{info.name}")
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if function.__module__ == module.__name__ and not name.startswith("_"):
                found[f"{info.name}.{name}"] = function
    return found


# AC7
def test_every_repository_function_has_a_probe() -> None:
    assert set(repository_functions()) == set(PROBES) | TENANT_LOOKUPS


# R13
def test_signatures_take_the_tenant_and_order_functions_the_customer() -> None:
    functions = {k: f for k, f in repository_functions().items() if k not in TENANT_LOOKUPS}
    assert any(name.startswith("orders.") for name in functions)

    for name, function in functions.items():
        parameters = inspect.signature(function).parameters
        assert list(parameters)[:2] == ["session", "tenant_id"], name
        assert parameters["tenant_id"].default is inspect.Parameter.empty, name
        if name.startswith("orders."):
            assert "customer_id" in parameters, name


async def run_probe(
    name: str,
    label: str,
    engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
    tenant_argument: UUID,
    leak_counter: LeakCounter,
) -> tuple[set[UUID], bool]:
    """Run one probe in tenant A's context and record it. Returns (IDs reached, RLS refused)."""
    before = snapshot(owner_conn, world.b.id)
    assert set(before) >= {world.b1.id, world.b.expired_demo.id}
    refused = False
    reached: set[UUID] = set()
    try:
        async with tenant_session(engine, world.a.id) as session:
            reached = await PROBES[name](session, world, tenant_argument)
    except DBAPIError as error:
        if "row-level security" not in str(error.orig):
            raise
        refused = True
    after = snapshot(owner_conn, world.b.id)

    changed = {row for row in before.keys() | after.keys() if before.get(row) != after.get(row)}
    leaked = leak_counter.record(
        f"{name} ({label})", reached | changed, before.keys() | after.keys()
    )
    assert leaked == 0
    return reached, refused


# AC7 (tenant A's own ID with tenant B's customer: what a forged customer ID would look like)
@each_probe
async def test_tenant_b_is_unreachable_with_tenant_a_argument(
    name: str,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    await run_probe(
        name, "app role", app_engine, owner_conn, two_tenants, two_tenants.a.id, leak_counter
    )


# AC7 (the wrong tenant ID reaches the repository: RLS alone has to stop it)
@each_probe
async def test_tenant_b_is_unreachable_with_tenant_b_argument(
    name: str,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    reached, refused = await run_probe(
        name,
        "app role, wrong tenant argument",
        app_engine,
        owner_conn,
        two_tenants,
        two_tenants.b.id,
        leak_counter,
    )

    assert reached == set()
    assert refused is (name == "users.create_demo_customer"), "only the insert is an error"


# AC8, CI only (no RLS here, so this proves the explicit filters work on their own)
@each_probe
async def test_filters_alone_protect_tenant_b(
    name: str,
    superuser_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    await run_probe(
        name,
        "superuser, filters only",
        superuser_engine,
        owner_conn,
        two_tenants,
        two_tenants.a.id,
        leak_counter,
    )


# ---------- The same functions do work for their own tenant ----------


async def test_user_functions_reach_their_own_tenant(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a, now = two_tenants.a, two_tenants.now
    async with tenant_session(app_engine, a.id) as session:
        by_id = await users.get_user(session, a.id, two_tenants.a1.id)
        by_email = await users.get_user_by_email(session, a.id, SHARED_EMAIL)
        assert by_id is not None and by_id is by_email

        async def signups(limit: int) -> list[Any]:
            return await users.recent_demo_signups(
                session,
                a.id,
                ip_hash=SHARED_IP_HASH,
                since=now - timedelta(hours=1),
                limit=limit,
            )

        demo = await users.create_demo_customer(
            session, a.id, ip_hash=SHARED_IP_HASH, now=now, expires_at=now + timedelta(hours=24)
        )
        assert (demo.role, demo.is_demo, demo.can_upload) == ("customer", True, False)
        assert demo.password_hash is None
        assert demo.email == f"demo-{demo.id}@veloura.example"
        assert await signups(10) == [now, a.expired_demo.created_at], "newest first"
        assert await signups(1) == [now]

        assert await users.delete_expired_demo_users(session, a.id, now=now) == 1
        assert await users.get_user(session, a.id, a.expired_demo.id) is None
        assert await users.get_user(session, a.id, demo.id) is not None


async def test_tenant_lookups_need_no_context(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a, b = two_tenants.a, two_tenants.b
    async with transaction(app_engine) as session:
        by_slug = await tenants.get_tenant_by_slug(session, a.slug)
        assert by_slug is not None and by_slug.id == a.id
        assert await tenants.get_tenant_by_slug(session, "unknown") is None
        by_id = await tenants.get_tenant(session, b.id)
        assert by_id is not None and by_id.slug == b.slug
        assert set(await tenants.list_tenant_ids(session)) == {a.id, b.id}
