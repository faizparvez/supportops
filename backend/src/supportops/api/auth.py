"""Sign in, sign out, and who am I (R20, R21, R44, R45; sign-in limit: spec 04, R43)."""

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.cookies import clear_auth_cookies, set_csrf_cookie, set_session_cookie
from supportops.auth.csrf import issue_csrf_token
from supportops.auth.dependencies import (
    Principal,
    csrf_binding,
    get_app_settings,
    get_principal,
    get_session_claims,
    not_authenticated,
)
from supportops.auth.passwords import verify_password
from supportops.auth.tokens import Role, SessionClaims, create_session_token, signing_key
from supportops.clock import Clock, get_clock
from supportops.config import Settings
from supportops.db.engine import require_engine
from supportops.db.models import Tenant, User
from supportops.db.repositories.tenants import get_tenant, get_tenant_by_slug
from supportops.db.repositories.users import get_user, get_user_by_email
from supportops.db.session import set_tenant, tenant_session, transaction
from supportops.demo.client_ip import hashed_client_ip
from supportops.ratelimit.limits import (
    LimitReached,
    account_key,
    give_back_login_attempt,
    reserve_login_attempt,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

AppSettings = Annotated[Settings, Depends(get_app_settings)]
Engine = Annotated[AsyncEngine, Depends(require_engine)]


class CsrfToken(BaseModel):
    csrf_token: str


class LoginRequest(BaseModel):
    # Bounded so oversized input is refused (422) before any database or argon2 work (SR2).
    tenant: str = Field(max_length=64)
    email: str = Field(max_length=254)  # RFC 5321's maximum address length
    password: str = Field(max_length=128)


class UserInfo(BaseModel):
    """What the SPA shows about the session. Never includes the token itself (R16)."""

    role: Role
    tenant_name: str
    is_demo: bool
    expires_at: datetime | None
    # Tells the SPA whether to show the upload form; the server guard stays the authority (R12).
    can_upload: bool
    # True for a demo admin who came from a customer chat, so the SPA offers "Back to my chat".
    can_return_to_customer: bool = False

    @classmethod
    def of(cls, tenant: Tenant, user: User, *, can_return: bool = False) -> "UserInfo":
        return cls(
            role=Role(user.role),
            tenant_name=tenant.name,
            is_demo=user.is_demo,
            expires_at=user.expires_at,
            can_upload=user.can_upload,
            can_return_to_customer=can_return,
        )


def start_session(
    response: Response,
    user: User,
    settings: Settings,
    now: datetime,
    *,
    demo_customer: User | None = None,
) -> None:
    """Set the session cookie and a CSRF token bound to it. Every kind of login ends here."""
    token, claims = create_session_token(user, settings, now, demo_customer=demo_customer)
    set_session_cookie(response, token, claims, settings)
    set_csrf_cookie(response, issue_csrf_token(signing_key(settings), claims.jti), settings)


@router.get("/csrf")
def csrf(request: Request, response: Response, settings: AppSettings) -> CsrfToken:
    """Issue a token for the current session, or for a visitor who is about to log in."""
    binding = csrf_binding(get_session_claims(request))
    token = issue_csrf_token(signing_key(settings), binding)
    set_csrf_cookie(response, token, settings)
    return CsrfToken(csrf_token=token)


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    settings: AppSettings,
    engine: Engine,
    clock: Annotated[Clock, Depends(get_clock)],
) -> UserInfo:
    """Password login. Every failure gives the same answer after the same work (R44).

    The attempt is counted first, per client IP and per account (R43): an attempt over either
    limit is refused before the tenant lookup and before Argon2, so a flood costs us nothing.
    """
    if settings.ip_hash_secret is None:  # Settings always fills it in (R40)
        raise RuntimeError("IP_HASH_SECRET is missing")
    ip_hash = hashed_client_ip(request, settings)
    account = account_key(body.tenant, body.email, settings.ip_hash_secret.get_secret_value())
    # The limit's window comes from the clock dependency, so tests can freeze it mid-window;
    # the session below keeps using the real time for its expiry.
    now = clock()
    try:
        window = await reserve_login_attempt(
            engine, settings, ip_hash=ip_hash, account=account, now=now
        )
    except LimitReached as limit:
        logger.info("Sign-in limit reached")
        raise HTTPException(
            status_code=429,
            detail="Too many sign-in attempts",
            headers={"Retry-After": str(limit.retry_after)},
        ) from None
    user: User | None = None
    async with transaction(engine) as session:
        tenant = await get_tenant_by_slug(session, body.tenant)
        if tenant is not None:
            await set_tenant(session, tenant.id)
            user = await get_user_by_email(session, tenant.id, body.email)
    # The transaction is over: hashing is slow and must not hold a database connection.
    password_ok = await verify_password(body.password, user.password_hash if user else None)
    if tenant is None or user is None or not password_ok:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    # Only failures stay counted, so the real admin isn't locked out by their own logins.
    await give_back_login_attempt(engine, ip_hash=ip_hash, account=account, window=window)
    start_session(response, user, settings, datetime.now(UTC))
    return UserInfo.of(tenant, user)


@router.post("/logout", status_code=204)
def logout(response: Response, settings: AppSettings) -> None:
    """Clear the cookies. The token itself stays valid until it expires (R45)."""
    clear_auth_cookies(response, settings)


@router.get("/me")
async def me(
    principal: Annotated[Principal, Depends(get_principal)],
    claims: Annotated[SessionClaims | None, Depends(get_session_claims)],
    engine: Engine,
) -> UserInfo:
    """The signed-in user, or 401 if their row is gone although the token is still valid."""
    async with tenant_session(engine, principal.tenant_id) as session:
        tenant = await get_tenant(session, principal.tenant_id)
        user = await get_user(session, principal.tenant_id, principal.user_id)
    if tenant is None or user is None:
        raise not_authenticated()
    can_return = claims is not None and claims.demo_customer_id is not None
    return UserInfo.of(tenant, user, can_return=can_return)
