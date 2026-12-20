"""Two customers of the same tenant can't see each other's orders (AC9, R13).

RLS separates tenants, not customers: here only the repository's customer filter protects
the data, so it gets its own tests.
"""

from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, session_token, use_session
from support.leaks import LeakCounter
from support.tenants import SHARED_IP_HASH, SeededUser, TwoTenants
from supportops.config import Settings
from supportops.db.repositories import orders, users
from supportops.db.session import tenant_session

pytestmark = pytest.mark.integration


# AC9
async def test_list_orders_returns_only_that_customers_orders(
    app_engine: AsyncEngine, two_tenants: TwoTenants, leak_counter: LeakCounter
) -> None:
    a, a1, a2 = two_tenants.a, two_tenants.a1, two_tenants.a2
    async with tenant_session(app_engine, a.id) as session:
        listed = await orders.list_orders(session, a.id, a2.id)

    returned = {row.id for order in listed for row in (order, *order.items)}
    foreign = {id_ for order in a1.orders for id_ in (order.id, order.item_id)}
    assert leak_counter.record("orders.list_orders (A2 against A1)", returned, foreign) == 0
    assert [order.id for order in listed] == [a2.orders[1].id, a2.orders[0].id], "newest first"
    assert [[item.id for item in order.items] for order in listed] == [
        [a2.orders[1].item_id],
        [a2.orders[0].item_id],
    ]


async def test_list_orders_of_an_unknown_customer_is_empty(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    async with tenant_session(app_engine, two_tenants.a.id) as session:
        assert await orders.list_orders(session, two_tenants.a.id, uuid4()) == []


# AC9, R27 (copies belong to the new customer: new IDs, same numbers, shifted dates)
async def test_copy_orders_gives_the_new_customer_separate_rows(
    app_engine: AsyncEngine, two_tenants: TwoTenants, leak_counter: LeakCounter
) -> None:
    a, a2, now = two_tenants.a, two_tenants.a2, two_tenants.now
    shift = timedelta(days=40)
    async with tenant_session(app_engine, a.id) as session:
        demo = await users.create_demo_customer(
            session, a.id, ip_hash=SHARED_IP_HASH, now=now, expires_at=now + timedelta(hours=24)
        )
        copied = await orders.copy_orders(
            session, a.id, source_customer_id=a2.id, customer_id=demo.id, shift=shift
        )

    async with tenant_session(app_engine, a.id) as session:
        copies = await orders.list_orders(session, a.id, demo.id)
        originals = await orders.list_orders(session, a.id, a2.id)

    returned = {row.id for order in copies for row in (order, *order.items)}
    existing = a.ids("orders") | a.ids("order_items")
    assert leak_counter.record("orders.copy_orders (shared rows)", returned, existing) == 0
    assert copied == len(copies) == len(originals) == 2
    for copy, original in zip(copies, originals, strict=True):
        assert copy.order_number == original.order_number
        assert copy.placed_at == original.placed_at + shift
        assert copy.delivered_at is None
        assert (copy.status, copy.total_cents) == (original.status, original.total_cents)
        assert [
            (i.sku, i.name, i.size, i.qty, i.price_cents, i.final_sale) for i in copy.items
        ] == [(i.sku, i.name, i.size, i.qty, i.price_cents, i.final_sale) for i in original.items]


async def orders_over_http(app: FastAPI, token: str, params: dict[str, str]) -> set[UUID]:
    async with api_client(app) as client:
        use_session(client, token)
        response = await client.get("/orders", params=params)
    assert response.status_code == 200
    return {UUID(order["id"]) for order in response.json()}


def order_ids(user: SeededUser) -> set[UUID]:
    return {order.id for order in user.orders}


# AC9 (the IDs come from the session, so asking for someone else's changes nothing)
async def test_get_orders_ignores_customer_and_tenant_parameters(
    api_app: FastAPI,
    api_settings: Settings,
    two_tenants: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    a, b, a1, a2 = two_tenants.a, two_tenants.b, two_tenants.a1, two_tenants.a2
    token = session_token(api_settings, tenant_id=a.id, user_id=a2.id)
    attempts = {
        "no parameters": {},
        "A1's customer ID": {"customer_id": str(a1.id)},
        "B1's customer and tenant ID": {
            "customer_id": str(two_tenants.b1.id),
            "tenant_id": str(b.id),
        },
    }

    for label, params in attempts.items():
        returned = await orders_over_http(api_app, token, params)

        foreign = (a.ids("orders") - order_ids(a2)) | b.ids("orders")
        assert leak_counter.record(f"GET /orders ({label})", returned, foreign) == 0
        assert returned == order_ids(a2)


# AC9 (a session can't mix tenants, but if one did, both layers still return nothing)
async def test_get_orders_for_another_tenants_customer_is_empty(
    api_app: FastAPI,
    api_settings: Settings,
    two_tenants: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    b = two_tenants.b
    token = session_token(api_settings, tenant_id=two_tenants.a.id, user_id=two_tenants.b1.id)

    returned = await orders_over_http(api_app, token, {})

    assert leak_counter.record("GET /orders (mixed session)", returned, b.ids("orders")) == 0
    assert returned == set()
