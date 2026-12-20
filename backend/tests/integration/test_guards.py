"""Role and upload guards, through test-only routes (AC14, R18, R19)."""

from typing import Annotated
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import APIRouter, Depends, FastAPI

from support.api import api_client, insert_admin, session_token, use_session
from support.tenants import TwoTenants, set_tenant
from supportops.auth.dependencies import Principal, require_role, require_upload_admin
from supportops.auth.tokens import Role
from supportops.config import Settings

pytestmark = pytest.mark.integration

PATHS = ("/test/admin", "/test/upload")

router = APIRouter()


@router.get("/test/admin")
def admin_only(_: Annotated[Principal, Depends(require_role(Role.ADMIN))]) -> str:
    return "ok"


@router.get("/test/upload")
def upload_only(principal: Annotated[Principal, Depends(require_upload_admin)]) -> str:
    return str(principal.user_id)


@pytest.fixture
def app(api_app: FastAPI) -> FastAPI:
    api_app.include_router(router)
    return api_app


async def statuses(app: FastAPI, token: str | None) -> tuple[int, int]:
    """(admin route, upload route) for one browser."""
    async with api_client(app) as client:
        if token:
            use_session(client, token)
        codes = [(await client.get(path)).status_code for path in PATHS]
    return codes[0], codes[1]


def token_for(settings: Settings, tenant_id: UUID, user_id: UUID, role: str) -> str:
    return session_token(settings, tenant_id=tenant_id, user_id=user_id, role=role)


# AC14
async def test_customer_and_visitor_are_refused(
    app: FastAPI, api_settings: Settings, two_tenants: TwoTenants
) -> None:
    customer = token_for(api_settings, two_tenants.a.id, two_tenants.a1.id, "customer")

    assert await statuses(app, customer) == (403, 403)
    assert await statuses(app, None) == (401, 401)


# AC14 (the demo admin: an admin session, but no upload right)
async def test_admin_without_the_flag_cannot_upload(
    app: FastAPI, api_settings: Settings, two_tenants: TwoTenants, owner_conn: psycopg.Connection
) -> None:
    admin = insert_admin(owner_conn, two_tenants.a.id, can_upload=False)

    assert await statuses(app, token_for(api_settings, two_tenants.a.id, admin, "admin")) == (
        200,
        403,
    )


# AC14 (the right is read on each call, so taking it away works at once)
async def test_losing_the_flag_takes_effect_with_the_same_token(
    app: FastAPI, api_settings: Settings, two_tenants: TwoTenants, owner_conn: psycopg.Connection
) -> None:
    admin = insert_admin(owner_conn, two_tenants.a.id, can_upload=True)
    token = token_for(api_settings, two_tenants.a.id, admin, "admin")
    assert await statuses(app, token) == (200, 200)

    with owner_conn.transaction():
        set_tenant(owner_conn, two_tenants.a.id)
        changed = owner_conn.execute("UPDATE users SET can_upload = false WHERE id = %s", (admin,))
        assert changed.rowcount == 1

    assert await statuses(app, token) == (200, 403)


# R19 (the row decides, not the token's role claim)
async def test_upload_guard_checks_the_row(
    app: FastAPI, api_settings: Settings, two_tenants: TwoTenants
) -> None:
    deleted = token_for(api_settings, two_tenants.a.id, uuid4(), "admin")
    customer_row = token_for(api_settings, two_tenants.a.id, two_tenants.a1.id, "admin")

    assert (await statuses(app, deleted))[1] == 401
    assert (await statuses(app, customer_row))[1] == 403


# AC14 (the test routes exist only in this file)
async def test_the_routes_are_not_in_a_normal_app(api_app: FastAPI) -> None:
    assert await statuses(api_app, None) == (404, 404)
