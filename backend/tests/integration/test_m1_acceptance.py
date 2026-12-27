"""Acceptance tests for spec 02 (M1): gaps left by the per-component tests, against a real Postgres.

AC1 (R2): test_users_columns_follow_the_spec
AC8 (CI only): test_customer_filter_works_without_rls
AC12: test_bad_tokens_for_a_real_user_get_the_same_401_on_every_data_route
AC13: test_login_responses_set_safe_cookies_and_never_show_the_token
AC14, AC33: test_seeded_admins_have_the_right_upload_rights
AC15: test_refused_demo_login_creates_nothing, test_token_from_an_earlier_login_is_refused
AC18: test_reseeding_leaves_every_demo_row_unchanged
AC19: test_demo_copy_equals_the_sample_with_dates_moved_to_the_click
AC23: test_one_ipv6_network_shares_the_cap_and_is_not_stored
AC24: test_cleanup_keeps_a_regular_user_with_a_past_expiry
AC33: test_seeded_users_without_a_password_cannot_log_in
AC34: test_short_password_leaves_an_existing_seed_unchanged
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from http.cookies import Morsel, SimpleCookie
from typing import Annotated, Any
from uuid import UUID

import jwt
import psycopg
import pytest
from fastapi import APIRouter, Depends, FastAPI
from httpx import AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.api import api_client, csrf_headers, session_token, use_session
from support.leaks import LeakCounter
from support.settings import TEST_JWT_SECRET, make_settings
from support.tenants import TwoTenants, count_rows, empty_database, set_tenant, snapshot
from supportops.auth.cookies import CSRF_COOKIE, SESSION_COOKIE
from supportops.auth.dependencies import Principal, require_upload_admin
from supportops.config import Settings
from supportops.db.engine import build_engine
from supportops.db.repositories.orders import list_orders
from supportops.db.session import tenant_session
from supportops.demo.cleanup import purge_expired_demo_users
from supportops.graph.runner import GraphRunner
from supportops.main import create_app
from supportops.seed.__main__ import main
from supportops.seed.data import PLANLOOM, VELOURA
from supportops.seed.seeder import seed

pytestmark = pytest.mark.integration

SeedDatabase = Callable[..., Awaitable[None]]

SEED_PASSWORD = "x" * 20  # what the seed_database fixture gives the upload admin
(SAMPLE_CUSTOMER,) = [user for user in VELOURA.users if user.role == "customer"]
(UPLOAD_ADMIN,) = [user for user in VELOURA.users if user.can_upload]
(DEMO_ADMIN,) = [user for user in VELOURA.users if user.is_demo]


async def click(client: AsyncClient, who: str) -> Response:
    """Press "Try as customer" or "Try as admin"."""
    return await client.post(f"/demo/{who}", headers=await csrf_headers(client))


async def log_in(client: AsyncClient, email: str, password: str = SEED_PASSWORD) -> Response:
    """Password login to Veloura."""
    body = {"tenant": VELOURA.slug, "email": email, "password": password}
    return await client.post("/auth/login", json=body, headers=await csrf_headers(client))


# ---------- Schema ----------


# AC1 (R2: the additions to architecture §2)
def test_users_columns_follow_the_spec(owner_conn: psycopg.Connection) -> None:
    rows = owner_conn.execute(
        "SELECT column_name, is_nullable, column_default FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name = 'users'"
    ).fetchall()
    columns = {name: (nullable, default) for name, nullable, default in rows}

    assert columns["can_upload"] == ("NO", "false")
    assert "created_at" in columns
    assert columns["password_hash"][0] == "YES", "demo users have no password"
    assert columns["ip_hash"][0] == "YES", "set only for demo customers"


# ---------- Isolation ----------


# AC8, CI only (no RLS here: A1 and A2 share a tenant, so only the customer filter can help)
async def test_customer_filter_works_without_rls(
    superuser_engine: AsyncEngine, two_tenants: TwoTenants, leak_counter: LeakCounter
) -> None:
    a, b, a2 = two_tenants.a, two_tenants.b, two_tenants.a2
    async with tenant_session(superuser_engine, a.id) as session:
        listed = await list_orders(session, a.id, a2.id)

    returned = {order.id for order in listed}
    own = {order.id for order in a2.orders}
    foreign = (a.ids("orders") | b.ids("orders")) - own
    assert leak_counter.record("orders.list_orders (superuser, A2)", returned, foreign) == 0
    assert returned == own


# ---------- Sessions and cookies ----------


# AC12 (a real user with real orders, so accepting any of these tokens would show data)
async def test_bad_tokens_for_a_real_user_get_the_same_401_on_every_data_route(
    api_app: FastAPI, two_tenants: TwoTenants
) -> None:
    now = int(datetime.now(UTC).timestamp())
    good: dict[str, Any] = {
        "sub": str(two_tenants.a1.id),
        "tenant_id": str(two_tenants.a.id),
        "role": "customer",
        "jti": "some-id",
        "iat": now,
        "exp": now + 600,
    }
    other_user = {**good, "sub": str(two_tenants.a2.id)}
    no_exp = {name: value for name, value in good.items() if name != "exp"}

    def sign(claims: dict[str, Any], secret: str = TEST_JWT_SECRET) -> str:
        return jwt.encode(claims, secret, algorithm="HS256")

    header, payload, _ = sign(good).split(".")
    bad_tokens = {
        "missing": None,
        "expired": sign({**good, "iat": now - 7200, "exp": now - 3600}),
        "tampered": f"{header}.{payload}.{sign(other_user).split('.')[2]}",
        "alg none": jwt.encode(good, "", algorithm="none"),
        "wrong secret": sign(good, "another-secret-that-is-long-enough-0123"),
        "no exp": sign(no_exp),
    }

    for path in ("/auth/me", "/orders"):
        async with api_client(api_app) as client:
            use_session(client, sign(good))
            assert (await client.get(path)).status_code == 200, f"control case, {path}"
        for case, token in bad_tokens.items():
            async with api_client(api_app) as client:
                if token is not None:
                    use_session(client, token)
                response = await client.get(path)
            assert response.status_code == 401, f"{case}, {path}"
            assert response.json() == {"detail": "Not authenticated"}, f"{case}, {path}"


def cookies_set_by(response: Response) -> dict[str, Morsel[str]]:
    parsed: dict[str, Morsel[str]] = {}
    for header in response.headers.get_list("set-cookie"):
        parsed.update(SimpleCookie(header))
    return parsed


# AC13 (the headers that all three login routes really send, not only the cookie helper)
@pytest.mark.parametrize(
    ("app_env", "secure"), [("production", True), ("test", True), ("development", False)]
)
async def test_login_responses_set_safe_cookies_and_never_show_the_token(
    app_env: str, secure: bool, app_database_url: SecretStr, seed_database: SeedDatabase
) -> None:
    await seed_database()
    app = create_app(make_settings(app_env=app_env, app_database_url=app_database_url))
    responses: dict[str, Response] = {}
    for route in ("customer", "admin", "password"):
        async with api_client(app) as client:
            if route == "password":
                responses[route] = await log_in(client, UPLOAD_ADMIN.email)
            else:
                responses[route] = await click(client, route)
    await app.state.database.engine.dispose()

    assert {route: r.status_code for route, r in responses.items()} == {
        "customer": 201,
        "admin": 200,
        "password": 200,
    }
    for route, response in responses.items():
        cookies = cookies_set_by(response)
        assert set(cookies) == {SESSION_COOKIE, CSRF_COOKIE}, route
        session = cookies[SESSION_COOKIE]
        assert session["httponly"] is True, route
        assert session["samesite"].lower() == "lax", route
        assert (session["path"], session["domain"]) == ("/", ""), route
        assert bool(session["secure"]) is secure, route
        assert session.value and session.value not in response.text, route


# ---------- CSRF ----------


# AC15 (the refusal comes before any work: no account, no session)
async def test_refused_demo_login_creates_nothing(
    api_app: FastAPI, seed_database: SeedDatabase, owner_conn: psycopg.Connection
) -> None:
    await seed_database()
    before = count_rows(owner_conn)
    async with api_client(api_app) as client:
        await csrf_headers(client)  # the cookie is there, only the header is missing
        missing = await client.post("/demo/customer")
        wrong = await client.post("/demo/customer", headers={"X-CSRF-Token": "wrong.token"})

        assert (missing.status_code, wrong.status_code) == (403, 403)
        assert SESSION_COOKIE not in client.cookies
    assert count_rows(owner_conn) == before


# AC15 (two real logins in one browser: the first session's token dies with it)
async def test_token_from_an_earlier_login_is_refused(
    api_app: FastAPI, seed_database: SeedDatabase
) -> None:
    await seed_database()
    async with api_client(api_app) as client:
        assert (await click(client, "admin")).status_code == 200
        earlier = await csrf_headers(client)
        assert (await click(client, "customer")).status_code == 201

        refused = await client.post("/auth/logout", headers=earlier)
        me = await client.get("/auth/me")
        accepted = await client.post("/auth/logout", headers=await csrf_headers(client))

    assert refused.status_code == 403
    assert (me.status_code, me.json()["role"]) == (200, "customer"), "still signed in"
    assert accepted.status_code == 204


# ---------- Seeded accounts ----------


# AC33, AC14 (the accounts the seeder really creates, through the real login routes)
async def test_seeded_admins_have_the_right_upload_rights(
    api_app: FastAPI, seed_database: SeedDatabase
) -> None:
    router = APIRouter()

    @router.get("/test/seeded-upload")
    def upload(principal: Annotated[Principal, Depends(require_upload_admin)]) -> str:
        return str(principal.tenant_id)

    api_app.include_router(router)
    await seed_database()

    async with api_client(api_app) as client:
        login = await log_in(client, UPLOAD_ADMIN.email)
        me = await client.get("/auth/me")
        allowed = await client.get("/test/seeded-upload")
    async with api_client(api_app) as client:
        assert (await click(client, "admin")).status_code == 200
        refused = await client.get("/test/seeded-upload")

    assert login.status_code == 200
    assert me.json() == {
        "role": "admin",
        "tenant_name": "Veloura Outfitters",
        "is_demo": False,
        "expires_at": None,
        "can_upload": True,
        "can_return_to_customer": False,
    }
    assert (allowed.status_code, allowed.json()) == (200, str(VELOURA.id))
    assert refused.status_code == 403, "the demo admin can't upload"


# AC33 (R23, R44: the one-click accounts can't be reached with a password, not even the admin's)
@pytest.mark.parametrize("email", [DEMO_ADMIN.email, SAMPLE_CUSTOMER.email])
async def test_seeded_users_without_a_password_cannot_log_in(
    email: str, api_app: FastAPI, seed_database: SeedDatabase
) -> None:
    await seed_database()
    async with api_client(api_app) as client:
        for password in (SEED_PASSWORD, ""):
            response = await log_in(client, email, password)

            assert response.status_code == 401
            assert response.json() == {"detail": "Invalid credentials"}
        assert SESSION_COOKIE not in client.cookies


# ---------- Seeder ----------


def demo_row_ids(conn: psycopg.Connection) -> set[UUID]:
    """IDs of every Veloura demo customer, their orders and their items."""
    with conn.transaction():
        set_tenant(conn, VELOURA.id)
        rows = conn.execute(
            "WITH demo AS (SELECT id FROM users WHERE is_demo AND role = 'customer'"
            "   AND tenant_id = %(tenant)s),"
            " copies AS (SELECT id FROM orders WHERE customer_id IN (SELECT id FROM demo))"
            " SELECT id FROM demo UNION ALL SELECT id FROM copies"
            " UNION ALL SELECT id FROM order_items WHERE order_id IN (SELECT id FROM copies)",
            {"tenant": VELOURA.id},
        ).fetchall()
    return {id_ for (id_,) in rows}


# AC18 (untouched means every column of the user, orders and items, not only that they exist)
async def test_reseeding_leaves_every_demo_row_unchanged(
    api_app: FastAPI,
    database_url: SecretStr,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
) -> None:
    await seed_database(datetime.now(UTC) - timedelta(days=3))
    async with api_client(api_app) as client:
        assert (await click(client, "customer")).status_code == 201
    ids = demo_row_ids(owner_conn)
    assert len(ids) > 50, "one user, 25 to 35 orders, and at least one item each"
    before = snapshot(owner_conn, VELOURA.id)

    engine = build_engine(database_url.get_secret_value())
    try:
        await seed(engine, admin_password=SEED_PASSWORD, now=datetime.now(UTC))
    finally:
        await engine.dispose()

    after = snapshot(owner_conn, VELOURA.id)
    assert {id_: after.get(id_) for id_ in ids} == {id_: before[id_] for id_ in ids}


# AC34 (a refused run must not damage a good seed either; 20 characters is the first length allowed)
def test_short_password_leaves_an_existing_seed_unchanged(
    database_url: SecretStr, owner_conn: psycopg.Connection
) -> None:
    empty_database(owner_conn)

    def run(password: str) -> int:
        return main(make_settings(database_url=database_url, seed_admin_password=password))

    def all_rows() -> list[dict[UUID, str]]:
        return [snapshot(owner_conn, tenant.id) for tenant in (VELOURA, PLANLOOM)]

    assert run("y" * 20) == 0
    before = all_rows()
    assert all(before)

    assert run("y" * 19) != 0
    assert run("") != 0
    assert all_rows() == before


# ---------- Demo login ----------


def without_ids_and_dates(order: dict[str, Any]) -> dict[str, Any]:
    kept = {k: v for k, v in order.items() if k not in {"id", "placed_at", "delivered_at"}}
    kept["items"] = sorted(kept["items"], key=lambda item: (item["sku"], item["size"] or ""))
    return kept


# AC19 (compares with the sample customer's own orders over HTTP, so it covers both dates and items)
async def test_demo_copy_equals_the_sample_with_dates_moved_to_the_click(
    api_app: FastAPI, api_settings: Settings, seed_database: SeedDatabase
) -> None:
    seeded = datetime.now(UTC) - timedelta(days=40)
    await seed_database(seeded)
    sample_token = session_token(
        api_settings, tenant_id=VELOURA.id, user_id=VELOURA.user_id(SAMPLE_CUSTOMER)
    )
    async with api_client(api_app) as sample_client, api_client(api_app) as visitor:
        use_session(sample_client, sample_token)
        sample = {o["order_number"]: o for o in (await sample_client.get("/orders")).json()}
        clicked = datetime.now(UTC)
        assert (await click(visitor, "customer")).status_code == 201
        copies = {o["order_number"]: o for o in (await visitor.get("/orders")).json()}

    assert "VO-10023" in copies
    assert copies.keys() == sample.keys()
    assert not {o["id"] for o in copies.values()} & {o["id"] for o in sample.values()}
    for number, copy in copies.items():
        original = sample[number]
        assert without_ids_and_dates(copy) == without_ids_and_dates(original), number
        for name in ("placed_at", "delivered_at"):
            if original[name] is None:
                assert copy[name] is None, f"{number} {name}"
                continue
            expected = datetime.fromisoformat(original[name]) - seeded + clicked
            drift = abs(datetime.fromisoformat(copy[name]) - expected)
            assert drift < timedelta(minutes=1), f"{number} {name}"


# AC23 (R31: one visitor has a whole /64, so a new address in it is still the same visitor)
async def test_one_ipv6_network_shares_the_cap_and_is_not_stored(
    api_settings: Settings,
    seed_database: SeedDatabase,
    owner_conn: psycopg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await seed_database()
    app = create_app(api_settings.model_copy(update={"demo_customers_per_hour": 1}))
    addresses = ("2001:db8:1:2::1", "2001:db8:1:2:ffff::9", "2001:db8:1:3::1")
    codes = []
    with caplog.at_level("DEBUG"):
        for address in addresses:
            async with api_client(app, client_ip=address) as client:
                codes.append((await click(client, "customer")).status_code)
    await app.state.database.engine.dispose()

    assert codes == [201, 429, 201], "same /64, then another one"
    tenants = owner_conn.execute("SELECT t::text FROM tenants AS t").fetchall()
    stored = "".join([*snapshot(owner_conn, VELOURA.id).values(), *(row for (row,) in tenants)])
    for text in (stored, caplog.text):
        assert "2001:db8" not in text


# ---------- Cleanup ----------


# AC24 (R33: both conditions are needed; a past expiry alone doesn't make someone a demo user)
async def test_cleanup_keeps_a_regular_user_with_a_past_expiry(
    app_engine: AsyncEngine,
    two_tenants: TwoTenants,
    owner_conn: psycopg.Connection,
    graph_runner: GraphRunner,
) -> None:
    a, a1, now = two_tenants.a, two_tenants.a1, two_tenants.now
    with owner_conn.transaction():
        set_tenant(owner_conn, a.id)
        changed = owner_conn.execute(
            "UPDATE users SET expires_at = %s WHERE id = %s", (now - timedelta(days=1), a1.id)
        )
        assert changed.rowcount == 1
    before = snapshot(owner_conn, a.id)

    assert await purge_expired_demo_users(app_engine, now, graph_runner) == 2, (
        "one expired demo per tenant"
    )

    after = snapshot(owner_conn, a.id)
    expired = a.expired_demo
    gone = {expired.id} | {id_ for order in expired.orders for id_ in (order.id, order.item_id)}
    assert after == {id_: row for id_, row in before.items() if id_ not in gone}
    assert a1.id in after
