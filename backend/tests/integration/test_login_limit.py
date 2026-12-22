"""Sign-in attempts are limited per client IP and per account, before any Argon2 work
(spec 04, AC35, R43)."""

import asyncio
from datetime import UTC, datetime

import psycopg
import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from support.api import api_client, csrf_headers, insert_admin
from support.counters import reset_rate_counters
from support.tenants import TwoTenants
from supportops.api import auth as auth_api
from supportops.auth import passwords
from supportops.clock import get_clock

pytestmark = pytest.mark.integration

ADMIN_EMAIL = "uploads@staff.example"
PASSWORD = "a-long-test-password-123"  # noqa: S105
WINDOW_SECONDS = 15 * 60  # LOGIN_WINDOW_MINUTES default
MID_WINDOW = datetime(2026, 12, 22, 15, 37, 30, tzinfo=UTC)  # 7.5 minutes into 15:30-15:45


@pytest.fixture
async def admin(api_app: FastAPI, two_tenants: TwoTenants, owner_conn: psycopg.Connection) -> None:
    """Tenant A's admin with a password, empty counters, and the clock frozen mid-window.

    With the real clock, attempts that straddle a quarter hour land in two windows and the
    limit is never reached, so the test would fail now and then.
    """
    api_app.dependency_overrides[get_clock] = lambda: lambda: MID_WINDOW
    reset_rate_counters(owner_conn)
    hashed = await passwords.hash_password(PASSWORD)
    insert_admin(owner_conn, two_tenants.a.id, email=ADMIN_EMAIL, password_hash=hashed)


@pytest.fixture
def verified(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts calls to verify_password from the login route: each one is an Argon2 run."""
    calls: list[int] = []
    real = auth_api.verify_password

    async def spy(password: str, password_hash: str | None) -> bool:
        calls.append(1)
        return await real(password, password_hash)

    monkeypatch.setattr(auth_api, "verify_password", spy)
    return calls


async def log_in(client: AsyncClient, *, password: str = "wrong-password") -> Response:  # noqa: S107
    body = {"tenant": "tenant-a", "email": ADMIN_EMAIL, "password": password}
    return await client.post("/auth/login", json=body, headers=await csrf_headers(client))


def assert_limited(response: Response) -> None:
    assert (response.status_code, response.json()) == (429, {"detail": "Too many sign-in attempts"})
    assert response.headers["retry-after"] == str(WINDOW_SECONDS // 2)  # 15:37:30 → 15:45


# AC35
@pytest.mark.usefixtures("admin")
async def test_the_eleventh_failure_from_one_ip_is_refused_without_argon2(
    api_app: FastAPI, verified: list[int]
) -> None:
    async with api_client(api_app) as client:
        failures = [(await log_in(client)).status_code for _ in range(10)]
        before = len(verified)
        eleventh = await log_in(client)

    assert failures == [401] * 10
    assert_limited(eleventh)
    assert len(verified) == before == 10


# AC35 (the account counter catches one account attacked from many addresses)
@pytest.mark.usefixtures("admin")
async def test_twenty_failures_on_one_account_from_twenty_ips_lock_that_account(
    api_app: FastAPI, verified: list[int]
) -> None:
    failures = []
    for n in range(20):
        async with api_client(api_app, client_ip=f"198.51.100.{n + 1}") as client:
            failures.append((await log_in(client)).status_code)
    async with api_client(api_app, client_ip="198.51.100.99") as client:
        twenty_first = await log_in(client)

    assert failures == [401] * 20
    assert_limited(twenty_first)
    assert len(verified) == 20


# AC35 (a successful login gives its count back, so the real admin isn't locked out)
@pytest.mark.usefixtures("admin")
async def test_successful_logins_do_not_use_up_the_count(api_app: FastAPI) -> None:
    async with api_client(api_app) as client:
        statuses = [(await log_in(client, password=PASSWORD)).status_code for _ in range(12)]

    assert statuses == [200] * 12


# AC35 (the count is taken before the password check, so parallel attempts can't slip past)
@pytest.mark.usefixtures("admin")
async def test_parallel_failures_from_one_ip_verify_at_most_ten_times(
    api_app: FastAPI, verified: list[int]
) -> None:
    async with api_client(api_app) as client:
        headers = await csrf_headers(client)
        body = {"tenant": "tenant-a", "email": ADMIN_EMAIL, "password": "wrong-password"}
        responses = await asyncio.gather(
            *(client.post("/auth/login", json=body, headers=headers) for _ in range(20))
        )

    statuses = sorted(response.status_code for response in responses)
    assert len(verified) <= 10
    assert statuses.count(401) <= 10
    assert statuses.count(429) >= 10
    assert set(statuses) <= {401, 429}
