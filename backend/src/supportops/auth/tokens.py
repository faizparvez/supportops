"""The session token: an HS256 JWT that says who is signed in (ADR-0012)."""

from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4

import jwt
from pydantic import BaseModel, SecretStr, ValidationError

from supportops.config import Settings
from supportops.db.models import User

ALGORITHM = "HS256"


class Role(StrEnum):
    """Who a user is within their tenant; matches the check constraint on users.role."""

    ADMIN = "admin"
    CUSTOMER = "customer"


class SessionClaims(BaseModel):
    """The token's content. Parsing into this type rejects a bad UUID or an unknown role."""

    sub: UUID
    tenant_id: UUID
    role: Role
    jti: str
    iat: int
    exp: int
    # Only on a demo admin's token: the demo customer whose approvals this admin may see (R30).
    demo_customer_id: UUID | None = None


# What a token must carry. demo_customer_id is optional, so every older token still decodes.
REQUIRED_CLAIMS = ["sub", "tenant_id", "role", "jti", "iat", "exp"]


def signing_key(settings: Settings) -> str:
    """The key for session and CSRF tokens. Settings always fills it in (R40)."""
    secret: SecretStr | None = settings.jwt_secret
    if secret is None:
        raise RuntimeError("JWT_SECRET is missing")
    return secret.get_secret_value()


def create_session_token(
    user: User, settings: Settings, now: datetime, *, demo_customer: User | None = None
) -> tuple[str, SessionClaims]:
    """Sign a session for this user, never lasting longer than the user does (R15).

    A demo admin's token can name the demo customer it is scoped to. It then also ends when
    that customer's account does, so the scope can't outlive the customer (R30).
    """
    expires = now + timedelta(hours=settings.session_ttl_hours)
    for account in (user, demo_customer):
        if account is not None and account.expires_at is not None:
            expires = min(expires, account.expires_at)
    claims = SessionClaims(
        sub=user.id,
        tenant_id=user.tenant_id,
        role=Role(user.role),
        jti=uuid4().hex,  # CSRF tokens are bound to this, so each login needs a new one
        iat=int(now.timestamp()),
        exp=int(expires.timestamp()),
        demo_customer_id=demo_customer.id if demo_customer is not None else None,
    )
    # exclude_none: a token without a scope looks exactly like one issued before the claim existed.
    payload = claims.model_dump(mode="json", exclude_none=True)
    token = jwt.encode(payload, signing_key(settings), algorithm=ALGORITHM)
    return token, claims


def decode_session_token(token: str, settings: Settings) -> SessionClaims | None:
    """Return the claims of a valid token. Every failure is None, so callers can't leak why."""
    try:
        payload = jwt.decode(
            token,
            signing_key(settings),
            # Fixed here, never taken from the token's own header: that would allow alg=none.
            algorithms=[ALGORITHM],
            # PyJWT only checks exp when it is there, so a token without one would last forever.
            options={"require": REQUIRED_CLAIMS},
        )
        return SessionClaims.model_validate(payload)
    except (jwt.InvalidTokenError, ValidationError):
        return None
