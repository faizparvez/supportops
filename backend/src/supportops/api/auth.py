"""Sign in, sign out, and who am I (R20, R21, R44, R45)."""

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
from supportops.auth.tokens import Role, create_session_token, signing_key
from supportops.config import Settings
from supportops.db.engine import require_engine
from supportops.db.models import Tenant, User
from supportops.db.repositories.tenants import get_tenant, get_tenant_by_slug
from supportops.db.repositories.users import get_user, get_user_by_email
from supportops.db.session import set_tenant, tenant_session, transaction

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

    @classmethod
    def of(cls, tenant: Tenant, user: User) -> "UserInfo":
        return cls(
            role=Role(user.role),
            tenant_name=tenant.name,
            is_demo=user.is_demo,
            expires_at=user.expires_at,
            can_upload=user.can_upload,
        )


def start_session(response: Response, user: User, settings: Settings, now: datetime) -> None:
    """Set the session cookie and a CSRF token bound to it. Every kind of login ends here."""
    token, claims = create_session_token(user, settings, now)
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
    body: LoginRequest, response: Response, settings: AppSettings, engine: Engine
) -> UserInfo:
    """Password login. Every failure gives the same answer after the same work (R44)."""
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
    start_session(response, user, settings, datetime.now(UTC))
    return UserInfo.of(tenant, user)


@router.post("/logout", status_code=204)
def logout(response: Response, settings: AppSettings) -> None:
    """Clear the cookies. The token itself stays valid until it expires (R45)."""
    clear_auth_cookies(response, settings)


@router.get("/me")
async def me(principal: Annotated[Principal, Depends(get_principal)], engine: Engine) -> UserInfo:
    """The signed-in user, or 401 if their row is gone although the token is still valid."""
    async with tenant_session(engine, principal.tenant_id) as session:
        tenant = await get_tenant(session, principal.tenant_id)
        user = await get_user(session, principal.tenant_id, principal.user_id)
    if tenant is None or user is None:
        raise not_authenticated()
    return UserInfo.of(tenant, user)
