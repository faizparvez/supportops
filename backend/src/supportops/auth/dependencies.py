"""What routes depend on to know who is calling and whether they may (R17-R20)."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.cookies import CSRF_COOKIE, SESSION_COOKIE
from supportops.auth.csrf import ANONYMOUS, csrf_token_is_valid, tokens_match
from supportops.auth.tokens import Role, SessionClaims, decode_session_token, signing_key
from supportops.config import Settings
from supportops.db.engine import require_engine
from supportops.db.repositories.users import get_user
from supportops.db.session import tenant_session

CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class Principal:
    """The verified caller. The only source of a tenant or customer ID in a route (R10)."""

    tenant_id: UUID
    user_id: UUID
    role: Role


def not_authenticated() -> HTTPException:
    """One 401 for every reason, so the response doesn't say what was wrong with a token."""
    return HTTPException(status_code=401, detail="Not authenticated")


def get_app_settings(request: Request) -> Settings:
    """The settings this app was built with, not the process-wide ones (R39)."""
    settings: Settings = request.app.state.settings
    return settings


def get_session_claims(request: Request) -> SessionClaims | None:
    """Read the session cookie; None for a visitor or a token that isn't valid."""
    token = request.cookies.get(SESSION_COOKIE)
    return decode_session_token(token, get_app_settings(request)) if token else None


def get_principal(
    claims: Annotated[SessionClaims | None, Depends(get_session_claims)],
) -> Principal:
    """Require a signed-in user."""
    if claims is None:
        raise not_authenticated()
    return Principal(tenant_id=claims.tenant_id, user_id=claims.sub, role=claims.role)


def require_role(role: Role) -> Callable[..., Principal]:
    """Build a dependency that lets only one role through."""

    def guard(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
        if principal.role is not role:
            raise HTTPException(status_code=403, detail="Not allowed")
        return principal

    return guard


async def require_upload_admin(
    principal: Annotated[Principal, Depends(require_role(Role.ADMIN))],
    engine: Annotated[AsyncEngine, Depends(require_engine)],
) -> Principal:
    """Require an admin who may upload. Reads the row each time, so removing the right works
    at once instead of when the token expires (R19).
    """
    async with tenant_session(engine, principal.tenant_id) as session:
        user = await get_user(session, principal.tenant_id, principal.user_id)
    if user is None:
        raise not_authenticated()
    if user.role != Role.ADMIN or not user.can_upload:
        raise HTTPException(status_code=403, detail="Not allowed")
    return principal


def csrf_binding(claims: SessionClaims | None) -> str:
    """What a CSRF token is tied to: this session, or "no session"."""
    return claims.jti if claims else ANONYMOUS


async def require_csrf(request: Request) -> None:
    """Reject a state-changing request that another site could have sent (R20).

    Applied to the whole app in create_app(), so a new route is protected by default.
    """
    if request.method in SAFE_METHODS:
        return
    header = request.headers.get(CSRF_HEADER, "")
    cookie = request.cookies.get(CSRF_COOKIE, "")
    secret = signing_key(get_app_settings(request))
    binding = csrf_binding(get_session_claims(request))
    if not tokens_match(header, cookie) or not csrf_token_is_valid(header, secret, binding):
        raise HTTPException(status_code=403, detail="CSRF check failed")
