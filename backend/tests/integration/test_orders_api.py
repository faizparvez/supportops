"""GET /orders (AC17, R22). Isolation between customers is in test_customer_isolation.py."""

import psycopg
import pytest
from fastapi import FastAPI

from support.api import api_client, insert_admin, session_token, use_session
from support.tenants import TwoTenants
from supportops.config import Settings

pytestmark = pytest.mark.integration


# AC17
async def test_orders_need_a_customer_session(
    api_app: FastAPI,
    api_settings: Settings,
    two_tenants: TwoTenants,
    owner_conn: psycopg.Connection,
) -> None:
    a = two_tenants.a
    admin = insert_admin(owner_conn, a.id)
    async with api_client(api_app) as client:
        visitor = await client.get("/orders")
        use_session(
            client, session_token(api_settings, tenant_id=a.id, user_id=admin, role="admin")
        )
        as_admin = await client.get("/orders")

    assert (visitor.status_code, visitor.json()) == (401, {"detail": "Not authenticated"})
    assert as_admin.status_code == 403


# R22
async def test_orders_have_their_items_newest_first(
    api_app: FastAPI, api_settings: Settings, two_tenants: TwoTenants
) -> None:
    a, a1 = two_tenants.a, two_tenants.a1
    async with api_client(api_app) as client:
        use_session(client, session_token(api_settings, tenant_id=a.id, user_id=a1.id))
        response = await client.get("/orders")

    assert response.status_code == 200
    body = response.json()
    assert [order["id"] for order in body] == [str(a1.orders[1].id), str(a1.orders[0].id)]
    newest = body[0]
    assert newest.pop("placed_at")
    assert newest == {
        "id": str(a1.orders[1].id),
        "order_number": "VO-10002",
        "status": "shipped",
        "delivered_at": None,
        "total_cents": 5000,
        "currency": "USD",
        "items": [
            {
                "sku": "SKU-1",
                "name": "Canvas sneaker",
                "size": "42",
                "qty": 1,
                "price_cents": 5000,
                "final_sale": False,
            }
        ],
    }
