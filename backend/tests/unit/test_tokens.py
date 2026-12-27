"""Session tokens: what goes in, and that every bad one is the same 401 (AC12, R15, R17)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import uuid4

import jwt
import pytest
from fastapi import Depends, FastAPI

from support.api import api_client, use_session
from support.settings import TEST_JWT_SECRET, make_settings
from supportops.auth.dependencies import Principal, get_principal
from supportops.auth.tokens import Role, create_session_token, decode_session_token
from supportops.db.models import User
from supportops.main import create_app

SETTINGS = make_settings(app_database_url=None, session_ttl_hours=2)
OTHER_SECRET = "another-secret-that-is-long-enough-0123"  # noqa: S105


def claims(**changes: Any) -> dict[str, Any]:
    """Valid claims; a change to None removes the claim."""
    now = int(datetime.now(UTC).timestamp())
    values = {
        "sub": str(uuid4()),
        "tenant_id": str(uuid4()),
        "role": "customer",
        "jti": "some-id",
        "iat": now,
        "exp": now + 600,
        **changes,
    }
    return {name: value for name, value in values.items() if value is not None}


def sign(payload: dict[str, Any], secret: str = TEST_JWT_SECRET, algorithm: str = "HS256") -> str:
    return jwt.encode(payload, secret, algorithm=algorithm)


def tampered() -> str:
    """A customer's token whose payload was changed to admin, keeping the old signature."""
    header, _, signature = sign(claims()).split(".")
    admin_payload = sign(claims(role="admin")).split(".")[1]
    return f"{header}.{admin_payload}.{signature}"


BAD_TOKENS: dict[str, Callable[[], str | None]] = {
    "missing": lambda: None,
    "expired": lambda: sign(claims(iat=1_000_000, exp=1_000_600)),
    "tampered": tampered,
    "alg none": lambda: sign(claims(), secret="", algorithm="none"),
    "wrong secret": lambda: sign(claims(), secret=OTHER_SECRET),
    "no exp": lambda: sign(claims(exp=None)),
    # Beyond AC12: signed correctly, but not something this app would issue.
    "not a JWT": lambda: "garbage",
    "other HMAC algorithm": lambda: sign(claims(), algorithm="HS512"),
    "bad user ID": lambda: sign(claims(sub="not-a-uuid")),
    "unknown role": lambda: sign(claims(role="superadmin")),
    "no tenant": lambda: sign(claims(tenant_id=None)),
}


def app_with_whoami() -> FastAPI:
    """A normal app plus one test-only route behind the real dependency."""
    app = create_app(SETTINGS)

    @app.get("/test/whoami")
    def whoami(principal: Annotated[Principal, Depends(get_principal)]) -> dict[str, str]:
        return {"user_id": str(principal.user_id), "role": principal.role}

    return app


# AC12
@pytest.mark.filterwarnings("ignore::jwt.InsecureKeyLengthWarning")  # the HS512 case, on purpose
@pytest.mark.parametrize("case", BAD_TOKENS)
async def test_every_bad_token_gives_the_same_401(case: str) -> None:
    token = BAD_TOKENS[case]()
    async with api_client(app_with_whoami()) as client:
        if token is not None:
            use_session(client, token)
        response = await client.get("/test/whoami")

    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated"}


# AC12 (the same helper's unchanged claims do work, so the cases above fail for their own reason)
async def test_a_good_token_becomes_the_principal() -> None:
    payload = claims(role="admin")
    async with api_client(app_with_whoami()) as client:
        use_session(client, sign(payload))
        response = await client.get("/test/whoami")

    assert response.status_code == 200
    assert response.json() == {"user_id": payload["sub"], "role": "admin"}


def user(expires_at: datetime | None = None) -> User:
    return User(id=uuid4(), tenant_id=uuid4(), role="customer", expires_at=expires_at)


# R15
def test_token_round_trip_and_default_lifetime() -> None:
    now, someone = datetime.now(UTC), user()

    token, created = create_session_token(someone, SETTINGS, now)

    assert decode_session_token(token, SETTINGS) == created
    assert (created.sub, created.tenant_id) == (someone.id, someone.tenant_id)
    assert created.role is Role.CUSTOMER
    assert created.exp - created.iat == 2 * 3600


# R15 (a demo session can't outlive its user)
@pytest.mark.parametrize(("expires_in", "lifetime"), [(1, 3600), (5, 2 * 3600)])
def test_lifetime_is_capped_at_the_users_expiry(expires_in: int, lifetime: int) -> None:
    now = datetime.now(UTC).replace(microsecond=0)

    _, created = create_session_token(user(now + timedelta(hours=expires_in)), SETTINGS, now)

    assert created.exp - created.iat == lifetime


# R20 (the CSRF token is bound to jti, so two logins must never share one)
def test_each_token_has_its_own_id() -> None:
    now, someone = datetime.now(UTC), user()

    ids = {create_session_token(someone, SETTINGS, now)[1].jti for _ in range(3)}

    assert len(ids) == 3


# R30 (a token from before the claim existed, or for a non-demo user, has no demo_customer_id)
def test_tokens_without_the_demo_claim_decode() -> None:
    payload = claims()
    assert "demo_customer_id" not in payload

    decoded = decode_session_token(sign(payload), SETTINGS)

    assert decoded is not None and decoded.demo_customer_id is None


# R30, AC38 (the admin token stops at whichever of the admin's or the customer's expiry is first)
def test_demo_admin_token_is_cut_at_the_customers_expiry() -> None:
    now = datetime.now(UTC).replace(microsecond=0)
    admin, customer = user(), user(now + timedelta(minutes=30))

    token, created = create_session_token(admin, SETTINGS, now, demo_customer=customer)

    assert created.demo_customer_id == customer.id
    assert created.exp - created.iat == 30 * 60
    decoded = decode_session_token(token, SETTINGS)
    assert decoded is not None and decoded.demo_customer_id == customer.id
