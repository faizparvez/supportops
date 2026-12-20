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


def signing_key(settings: Settings) -> str:
    """The key for session and CSRF tokens. Settings always fills it in (R40)."""
    secret: SecretStr | None = settings.jwt_secret
    if secret is None:
        raise RuntimeError("JWT_SECRET is missing")
    return secret.get_secret_value()


def create_session_token(
    user: User, settings: Settings, now: datetime
) -> tuple[str, SessionClaims]:
    """Sign a session for this user, never lasting longer than the user does (R15)."""
    expires = now + timedelta(hours=settings.session_ttl_hours)
    if user.expires_at is not None:
        expires = min(expires, user.expires_at)
    claims = SessionClaims(
        sub=user.id,
        tenant_id=user.tenant_id,
        role=Role(user.role),
        jti=uuid4().hex,  # CSRF tokens are bound to this, so each login needs a new one
        iat=int(now.timestamp()),
        exp=int(expires.timestamp()),
    )
    token = jwt.encode(claims.model_dump(mode="json"), signing_key(settings), algorithm=ALGORITHM)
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
            options={"require": list(SessionClaims.model_fields)},
        )
        return SessionClaims.model_validate(payload)
    except (jwt.InvalidTokenError, ValidationError):
        return None
