"""Which customer's approvals a demo admin may see (AC22, AC38; design "Admin scope")."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID, uuid4

import psycopg
import pytest
from fastapi import Depends, FastAPI
from httpx import AsyncClient

from support.api import api_client, csrf_headers, insert_admin, use_session
from support.tenants import set_tenant
from supportops.auth.cookies import SESSION_COOKIE
from supportops.auth.scope import AdminScope, get_admin_scope
from supportops.auth.tokens import create_session_token, decode_session_token
from supportops.config import Settings
from supportops.db.models import User
from supportops.main import create_app
from supportops.seed.data import VELOURA

pytestmark = pytest.mark.integration

SeedDatabase = Callable[..., Awaitable[None]]


def app_with_scope(settings: Settings) -> FastAPI:
    """The real app plus one test-only route that shows the scope the dependency resolved."""
    app = create_app(settings)

    @app.get("/test/scope")
    async def scope(
        resolved: Annotated[AdminScope, Depends(get_admin_scope)],
    ) -> dict[str, str | None]:
        return {
            "kind": resolved.kind,
            "customer_id": str(resolved.customer_id) if resolved.customer_id else None,
        }

    return app


async def click(client: AsyncClient, who: str) -> Any:
    return await client.post(f"/demo/{who}", headers=await csrf_headers(client))


def claims_of(client: AsyncClient, settings: Settings) -> Any:
    claims = decode_session_token(client.cookies[SESSION_COOKIE], settings)
    assert claims is not None
    return claims


async def demo_customer(client: AsyncClient, settings: Settings) -> UUID:
    """Sign in as a new demo customer and return their id."""
    assert (await click(client, "customer")).status_code == 201
    return claims_of(client, settings).sub  # type: ignore[no-any-return]


def expire_user(conn: psycopg.Connection, user_id: UUID) -> None:
    with conn.transaction():
        set_tenant(conn, VELOURA.id)
        conn.execute(
            "UPDATE users SET expires_at = %s WHERE id = %s",
            (datetime.now(UTC) - timedelta(minutes=1), user_id),
        )


async def scope_of(client: AsyncClient) -> tuple[int, dict[str, Any]]:
    response = await client.get("/test/scope")
    return response.status_code, response.json()


# AC22 (a demo admin who came from a customer session sees only that customer)
async def test_try_as_admin_after_a_customer_scopes_to_that_customer(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, api_settings)
        assert (await click(client, "admin")).status_code == 200
        claims = claims_of(client, api_settings)
        status, body = await scope_of(client)
    await app.state.database.engine.dispose()

    assert claims.demo_customer_id == customer_id
    assert (status, body) == (200, {"kind": "customer", "customer_id": str(customer_id)})


# AC22 (no customer session: nothing to look at, rather than every customer's refunds)
@pytest.mark.parametrize("cookie", ["none", "expired"])
async def test_try_as_admin_without_a_usable_customer_cookie_is_empty(
    cookie: str, api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        if cookie == "expired":
            now = datetime.now(UTC) - timedelta(days=3)
            customer = User(id=uuid4(), tenant_id=VELOURA.id, role="customer")
            use_session(client, create_session_token(customer, api_settings, now)[0])
        assert (await click(client, "admin")).status_code == 200
        claims = claims_of(client, api_settings)
        status, body = await scope_of(client)
    await app.state.database.engine.dispose()

    assert claims.demo_customer_id is None
    assert (status, body) == (200, {"kind": "none", "customer_id": None})


# AC22 (the customer's row has expired even though the cookie is still signed)
async def test_try_as_admin_with_an_expired_customer_row_is_empty(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, api_settings)
        expire_user(owner_conn, customer_id)
        assert (await click(client, "admin")).status_code == 200
        claims = claims_of(client, api_settings)
    await app.state.database.engine.dispose()

    assert claims.demo_customer_id is None


# AC22 (pressing "Try as admin" again must not widen or drop the scope)
@pytest.mark.parametrize("had_claim", [True, False])
async def test_try_as_admin_from_a_demo_admin_session_keeps_the_claim(
    had_claim: bool, api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, api_settings) if had_claim else None
        await click(client, "admin")
        assert (await click(client, "admin")).status_code == 200
        claims = claims_of(client, api_settings)
    await app.state.database.engine.dispose()

    assert claims.demo_customer_id == customer_id


# AC38 (an admin token must never outlast the customer it is scoped to)
async def test_admin_token_does_not_outlive_the_customer(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    settings = api_settings.model_copy(update={"session_ttl_hours": 48})
    app = app_with_scope(settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, settings)
        await click(client, "admin")
        claims = claims_of(client, settings)
    await app.state.database.engine.dispose()
    with owner_conn.transaction():
        set_tenant(owner_conn, VELOURA.id)
        row = owner_conn.execute(
            "SELECT expires_at FROM users WHERE id = %s", (customer_id,)
        ).fetchone()
    assert row is not None
    assert claims.exp <= row[0].timestamp()


# AC38 (the customer expired after the admin session started: refuse, don't fall back to all)
async def test_expired_claim_customer_gives_401(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, api_settings)
        await click(client, "admin")
        expire_user(owner_conn, customer_id)
        status, body = await scope_of(client)
    await app.state.database.engine.dispose()

    assert (status, body) == (401, {"detail": "Not authenticated"})


# AC38 (a claim for someone who isn't there is the same refusal)
async def test_claim_for_a_missing_customer_gives_401(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    ghost = User(id=uuid4(), tenant_id=VELOURA.id, role="customer")
    async with api_client(app) as client:
        await click(client, "admin")
        admin = claims_of(client, api_settings)
        demo_admin = User(id=admin.sub, tenant_id=admin.tenant_id, role="admin")
        token = create_session_token(
            demo_admin, api_settings, datetime.now(UTC), demo_customer=ghost
        )[0]
        use_session(client, token)
        status, _ = await scope_of(client)
    await app.state.database.engine.dispose()

    assert status == 401


# AC22 (a real admin sees the whole tenant; a claim in their token changes nothing)
async def test_real_admin_scope_is_the_tenant_and_ignores_a_claim(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    admin_id = insert_admin(owner_conn, VELOURA.id)
    admin = User(id=admin_id, tenant_id=VELOURA.id, role="admin")
    other = User(id=uuid4(), tenant_id=VELOURA.id, role="customer")
    async with api_client(app) as client:
        for claim in (None, other):
            token = create_session_token(
                admin, api_settings, datetime.now(UTC), demo_customer=claim
            )[0]
            use_session(client, token)
            assert await scope_of(client) == (200, {"kind": "tenant", "customer_id": None})
    await app.state.database.engine.dispose()


# AC22 (two browsers, two scopes: nothing is shared between them)
async def test_two_demo_admins_each_resolve_their_own_customer(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as first, api_client(app) as second:
        one = await demo_customer(first, api_settings)
        two = await demo_customer(second, api_settings)
        await click(first, "admin")
        await click(second, "admin")
        seen_first = await scope_of(first)
        seen_second = await scope_of(second)
    await app.state.database.engine.dispose()

    assert one != two
    assert seen_first == (200, {"kind": "customer", "customer_id": str(one)})
    assert seen_second == (200, {"kind": "customer", "customer_id": str(two)})


# AC22 ("Back to my chat" gives the visitor their customer session again)
async def test_back_to_customer_reissues_the_customer_session(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, api_settings)
        await click(client, "admin")
        me_as_admin = (await client.get("/auth/me")).json()
        response = await click(client, "back-to-customer")
        claims = claims_of(client, api_settings)
        me_again = (await client.get("/auth/me")).json()
        orders = await client.get("/orders")
    await app.state.database.engine.dispose()

    assert me_as_admin["can_return_to_customer"] is True
    assert response.status_code == 200 and response.json()["role"] == "customer"
    assert (claims.sub, claims.role.value, claims.demo_customer_id) == (
        customer_id,
        "customer",
        None,
    )
    assert me_again["can_return_to_customer"] is False
    assert orders.status_code == 200


# AC22 (no claim means nowhere to go back to)
async def test_back_to_customer_without_a_claim_gives_403(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        await click(client, "admin")
        me = (await client.get("/auth/me")).json()
        response = await click(client, "back-to-customer")
    await app.state.database.engine.dispose()

    assert me["can_return_to_customer"] is False
    assert response.status_code == 403


# AC38 (the customer expired: there is no session to give back)
async def test_back_to_customer_for_an_expired_customer_gives_401(
    api_settings: Settings, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        customer_id = await demo_customer(client, api_settings)
        await click(client, "admin")
        expire_user(owner_conn, customer_id)
        response = await click(client, "back-to-customer")
    await app.state.database.engine.dispose()

    assert response.status_code == 401


# AC22 (only a demo admin can use it: a customer or anonymous visitor has no admin session)
async def test_back_to_customer_refuses_a_customer_session(
    api_settings: Settings, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = app_with_scope(api_settings)
    async with api_client(app) as client:
        await demo_customer(client, api_settings)
        response = await click(client, "back-to-customer")
    await app.state.database.engine.dispose()

    assert response.status_code == 403
