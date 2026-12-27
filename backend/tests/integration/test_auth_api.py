"""GET /auth/me and GET /auth/csrf (AC16, R20, R21)."""

import psycopg
import pytest
from fastapi import FastAPI

from support.api import api_client, insert_admin, session_token, use_session
from support.tenants import TwoTenants, set_tenant
from supportops.auth.cookies import CSRF_COOKIE
from supportops.config import Settings

pytestmark = pytest.mark.integration

NOT_AUTHENTICATED = {"detail": "Not authenticated"}


# AC16
async def test_me_for_a_customer_and_an_admin(
    api_app: FastAPI,
    api_settings: Settings,
    two_tenants: TwoTenants,
    owner_conn: psycopg.Connection,
) -> None:
    a, b = two_tenants.a, two_tenants.b
    admin_b = insert_admin(owner_conn, b.id)
    upload_admin_a = insert_admin(owner_conn, a.id, email="upload@staff.example", can_upload=True)
    people = [
        (a, two_tenants.a1.id, "customer", "Tenant-A", False),
        (b, admin_b, "admin", "Tenant-B", False),
        (a, upload_admin_a, "admin", "Tenant-A", True),  # R12: read from the user's row
    ]

    for tenant, user_id, role, tenant_name, can_upload in people:
        async with api_client(api_app) as client:
            token = session_token(api_settings, tenant_id=tenant.id, user_id=user_id, role=role)
            use_session(client, token)
            response = await client.get("/auth/me")

        assert response.status_code == 200
        assert response.json() == {
            "role": role,
            "tenant_name": tenant_name,
            "is_demo": False,
            "expires_at": None,
            "can_upload": can_upload,
            "can_return_to_customer": False,
        }


# R21 (the SPA can show how long a demo session lasts)
async def test_me_for_a_demo_user_has_the_expiry(
    api_app: FastAPI, api_settings: Settings, two_tenants: TwoTenants
) -> None:
    async with api_client(api_app) as client:
        demo = two_tenants.a.expired_demo.id
        use_session(client, session_token(api_settings, tenant_id=two_tenants.a.id, user_id=demo))
        body = (await client.get("/auth/me")).json()

    assert body["is_demo"] is True
    assert body["expires_at"] is not None


# AC16
async def test_me_is_401_once_the_user_is_deleted(
    api_app: FastAPI,
    api_settings: Settings,
    two_tenants: TwoTenants,
    owner_conn: psycopg.Connection,
) -> None:
    a, a1 = two_tenants.a, two_tenants.a1
    async with api_client(api_app) as client:
        use_session(client, session_token(api_settings, tenant_id=a.id, user_id=a1.id))
        assert (await client.get("/auth/me")).status_code == 200

        with owner_conn.transaction():
            set_tenant(owner_conn, a.id)
            owner_conn.execute("DELETE FROM users WHERE id = %s", (a1.id,))
        response = await client.get("/auth/me")

    assert (response.status_code, response.json()) == (401, NOT_AUTHENTICATED)


async def test_me_without_a_session_is_401(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        response = await client.get("/auth/me")

    assert (response.status_code, response.json()) == (401, NOT_AUTHENTICATED)


# R20
async def test_csrf_token_is_in_the_body_and_the_cookie(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        response = await client.get("/auth/csrf")

        assert response.status_code == 200
        assert response.json() == {"csrf_token": client.cookies[CSRF_COOKIE]}
