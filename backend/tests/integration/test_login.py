"""Password login and logout (AC13, AC15, AC33, R44, R45)."""

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from support.api import api_client, csrf_headers, insert_admin
from support.counters import reset_rate_counters
from support.tenants import SHARED_EMAIL, TwoTenants
from supportops.auth import passwords
from supportops.auth.cookies import CSRF_COOKIE, SESSION_COOKIE

pytestmark = pytest.mark.integration

ADMIN_EMAIL = "uploads@staff.example"
PASSWORD = "a-long-test-password-123"  # noqa: S105


@pytest.fixture
async def admin_with_password(two_tenants: TwoTenants, owner_conn: psycopg.Connection) -> str:
    """Tenant A's upload admin; returns the stored hash. Counters start empty, so earlier
    failed logins from the test client's address can't hit the sign-in limit (R43)."""
    reset_rate_counters(owner_conn)
    hashed = await passwords.hash_password(PASSWORD)
    insert_admin(
        owner_conn, two_tenants.a.id, email=ADMIN_EMAIL, can_upload=True, password_hash=hashed
    )
    return hashed


async def log_in(
    client: AsyncClient,
    *,
    tenant: str = "tenant-a",
    email: str = ADMIN_EMAIL,
    password: str = PASSWORD,
) -> Response:
    body = {"tenant": tenant, "email": email, "password": password}
    return await client.post("/auth/login", json=body, headers=await csrf_headers(client))


# AC33, AC13
@pytest.mark.usefixtures("admin_with_password")
async def test_login_gives_a_session_with_role_and_tenant(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        response = await log_in(client, email=ADMIN_EMAIL.upper())
        me = await client.get("/auth/me")
        token = client.cookies[SESSION_COOKIE]

    expected = {
        "role": "admin",
        "tenant_name": "Tenant-A",
        "is_demo": False,
        "expires_at": None,
        "can_upload": True,
        "can_return_to_customer": False,
    }
    assert (response.status_code, response.json()) == (200, expected)
    assert me.json() == expected
    assert token not in response.text


# R44 (the email and password are right, but for another tenant)
@pytest.mark.usefixtures("admin_with_password")
async def test_login_is_per_tenant(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        assert (await log_in(client, tenant="tenant-b")).status_code == 401


# AC33 (same answer and same work, so neither the body nor the time says which accounts exist)
async def test_all_login_failures_look_the_same(
    api_app: FastAPI, admin_with_password: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    checked: list[str] = []
    real = passwords._PASSWORD_HASH.verify

    def spy(password: str, password_hash: str) -> bool:
        checked.append(password_hash)
        return real(password, password_hash)

    monkeypatch.setattr(passwords._PASSWORD_HASH, "verify", spy)
    failures = {
        "unknown tenant": ({"tenant": "nobody"}, passwords.DUMMY_HASH),
        "unknown email": ({"email": "nobody@staff.example"}, passwords.DUMMY_HASH),
        "no password set": ({"email": SHARED_EMAIL}, passwords.DUMMY_HASH),
        "wrong password": ({"password": "wrong"}, admin_with_password),
    }

    for case, (changes, expected_hash) in failures.items():
        checked.clear()
        async with api_client(api_app) as client:
            response = await log_in(client, **changes)

            assert response.status_code == 401, case
            assert response.json() == {"detail": "Invalid credentials"}, case
            assert checked == [expected_hash], f"{case}: exactly one verification"
            assert SESSION_COOKIE not in client.cookies, case


# R44, SR2 (oversized fields are refused before any database or argon2 work)
@pytest.mark.parametrize(
    "changes",
    [
        {"password": "x" * 129},
        {"tenant": "t" * 65},
        {"email": "e" * 243 + "@example.com"},  # 255 characters
    ],
)
async def test_oversized_fields_are_rejected(api_app: FastAPI, changes: dict[str, str]) -> None:
    async with api_client(api_app) as client:
        assert (await log_in(client, **changes)).status_code == 422


# AC15 (login replaces the CSRF token: the old one was bound to "no session")
@pytest.mark.usefixtures("admin_with_password")
async def test_login_issues_a_csrf_token_for_the_new_session(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        before = await csrf_headers(client)
        assert (await log_in(client)).status_code == 200
        after = client.cookies[CSRF_COOKIE]

        old = await client.post("/auth/logout", headers=before)
        new = await client.post("/auth/logout", headers={"X-CSRF-Token": after})

    assert (old.status_code, new.status_code) == (403, 204)


# AC33
@pytest.mark.usefixtures("admin_with_password")
async def test_logout_clears_both_cookies(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        await log_in(client)
        response = await client.post("/auth/logout", headers=await csrf_headers(client))

        assert response.status_code == 204
        assert SESSION_COOKIE not in client.cookies
        assert CSRF_COOKIE not in client.cookies
        assert (await client.get("/auth/me")).status_code == 401
