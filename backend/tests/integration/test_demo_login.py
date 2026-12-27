"""One-click demo login (AC13, AC19-AC21, R26-R29)."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import event

from support.api import api_client, csrf_headers
from support.leaks import LeakCounter
from support.tenants import count_rows, empty_database, set_tenant
from supportops.auth.cookies import SESSION_COOKIE
from supportops.auth.tokens import decode_session_token
from supportops.config import Settings
from supportops.main import create_app
from supportops.seed.data import VELOURA

pytestmark = pytest.mark.integration

SAMPLES = {order.order_number: order for order in VELOURA.users[0].order_templates}
SeedDatabase = Callable[..., Awaitable[None]]


async def click(client: AsyncClient, who: str) -> Response:
    """Press "Try as customer" or "Try as admin"."""
    return await client.post(f"/demo/{who}", headers=await csrf_headers(client))


async def my_orders(client: AsyncClient) -> list[dict[str, Any]]:
    response = await client.get("/orders")
    assert response.status_code == 200
    orders: list[dict[str, Any]] = response.json()
    return orders


# AC19 (the same numbers, but never the same rows)
async def test_two_visitors_get_separate_copies(
    api_app: FastAPI, seed_database: SeedDatabase, leak_counter: LeakCounter
) -> None:
    await seed_database()
    async with api_client(api_app) as first, api_client(api_app) as second:
        assert (await click(first, "customer")).status_code == 201
        assert (await click(second, "customer")).status_code == 201
        one, two = await my_orders(first), await my_orders(second)

    assert {o["order_number"] for o in one} == set(SAMPLES)
    assert {o["order_number"] for o in two} == set(SAMPLES)
    ids_one, ids_two = {UUID(o["id"]) for o in one}, {UUID(o["id"]) for o in two}
    assert leak_counter.record("GET /orders (demo 2 against 1)", ids_two, ids_one) == 0


# AC19 (seeded long ago, clicked now: "delivered 5 days ago" must still be true)
async def test_dates_are_relative_to_the_click(
    api_app: FastAPI, seed_database: SeedDatabase
) -> None:
    await seed_database(datetime.now(UTC) - timedelta(days=40))
    async with api_client(api_app) as client:
        await click(client, "customer")
        clicked = datetime.now(UTC)
        orders = await my_orders(client)

    for order in orders:
        days_ago = SAMPLES[order["order_number"]].delivered_days_ago
        if days_ago is None:
            assert order["delivered_at"] is None
            continue
        expected = clicked - timedelta(days=days_ago)
        assert abs(datetime.fromisoformat(order["delivered_at"]) - expected) < timedelta(minutes=1)


# AC20, AC13 (a 48-hour session setting is still cut to the 24-hour account)
async def test_the_session_ends_with_the_account(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    settings = api_settings.model_copy(update={"session_ttl_hours": 48})
    app = create_app(settings)
    clicked = datetime.now(UTC)
    async with api_client(app) as client:
        response = await click(client, "customer")
        me = (await client.get("/auth/me")).json()
        token = client.cookies[SESSION_COOKIE]
    await app.state.database.engine.dispose()

    body = response.json()
    assert (body["role"], body["tenant_name"], body["is_demo"]) == (
        "customer",
        "Veloura Outfitters",
        True,
    )
    assert me == body
    assert token not in response.text
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert abs(expires_at - clicked - timedelta(hours=24)) < timedelta(minutes=1)
    claims = decode_session_token(token, settings)
    assert claims is not None and claims.exp <= expires_at.timestamp()


# AC20 (all or nothing: a half-copied account would look like a bug to the visitor)
async def test_a_failure_while_copying_leaves_nothing(
    api_app: FastAPI, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    before = count_rows(owner_conn)
    failures: list[str] = []

    def fail_on_items(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if statement.startswith("INSERT INTO order_items"):
            failures.append(statement)
            raise RuntimeError("forced failure")

    event.listen(api_app.state.database.engine.sync_engine, "before_cursor_execute", fail_on_items)
    async with api_client(api_app, raise_app_exceptions=False) as client:
        response = await click(client, "customer")

        assert failures, "the failure happened after the user and orders were inserted"
        assert response.status_code == 500
        assert SESSION_COOKIE not in client.cookies
    assert count_rows(owner_conn) == before


# AC21
async def test_demo_admin_signs_in_without_new_rows(
    api_app: FastAPI, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    before = count_rows(owner_conn)
    async with api_client(api_app) as client:
        response = await click(client, "admin")
        me = await client.get("/auth/me")
        orders = await client.get("/orders")
        token = client.cookies[SESSION_COOKIE]

    expected = {
        "role": "admin",
        "tenant_name": "Veloura Outfitters",
        "is_demo": True,
        "expires_at": None,
        "can_upload": False,  # AC6: the demo admin may look but never upload
        "can_return_to_customer": False,  # no customer session came first
    }
    assert (response.status_code, response.json()) == (200, expected)
    assert me.json() == expected
    assert orders.status_code == 403
    assert token not in response.text
    assert count_rows(owner_conn) == before


# AC21
@pytest.mark.parametrize("who", ["customer", "admin"])
async def test_without_seed_data_both_routes_give_503(
    who: str, api_app: FastAPI, owner_conn: psycopg.Connection
) -> None:
    empty_database(owner_conn)
    async with api_client(api_app) as client:
        response = await click(client, who)

        assert (response.status_code, response.json()) == (503, {"detail": "Service unavailable"})
        assert SESSION_COOKIE not in client.cookies


# R29 (half a seed is as unusable as none, and must not create an empty account)
@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE tenants SET settings = '{}' WHERE id = %s",
        "DELETE FROM users WHERE tenant_id = %s",
        "DELETE FROM orders WHERE tenant_id = %s",
    ],
)
async def test_incomplete_seed_data_gives_503_and_no_rows(
    damage: str, api_app: FastAPI, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    with owner_conn.transaction():
        set_tenant(owner_conn, VELOURA.id)
        owner_conn.execute(damage, (VELOURA.id,))  # type: ignore[arg-type]
    before = count_rows(owner_conn)

    async with api_client(api_app) as client:
        assert (await click(client, "customer")).status_code == 503
    assert count_rows(owner_conn) == before
