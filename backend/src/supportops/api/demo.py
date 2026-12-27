"""One-click demo login routes (R26, R28-R30)."""

import logging
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from supportops.api.auth import AppSettings, Engine, UserInfo, start_session
from supportops.auth.dependencies import (
    Principal,
    get_session_claims,
    not_authenticated,
    require_role,
)
from supportops.auth.tokens import Role, SessionClaims
from supportops.db.models import User
from supportops.db.repositories.tenants import get_tenant
from supportops.db.session import tenant_session
from supportops.demo.client_ip import hashed_client_ip
from supportops.demo.login import (
    DemoCapReached,
    SeedDataMissing,
    create_demo_session_user,
    find_live_demo_customer,
    get_demo_admin,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/demo", tags=["demo"])


def _seed_data_missing() -> HTTPException:
    logger.warning("Demo login: sample data is missing, run `python -m supportops.seed`")
    return HTTPException(status_code=503, detail="Service unavailable")


# In both routes the cookies are set after the service returns, so only after its commit: a
# failed commit can't leave the visitor signed in as a user who doesn't exist.


@router.post("/customer", status_code=201)
async def demo_customer(
    request: Request, response: Response, settings: AppSettings, engine: Engine
) -> UserInfo:
    """Sign in as a new customer with a private copy of the sample orders."""
    now = datetime.now(UTC)
    try:
        tenant, user = await create_demo_session_user(
            engine,
            ip_hash=hashed_client_ip(request, settings),
            cap=settings.demo_customers_per_hour,
            now=now,
        )
    except SeedDataMissing:
        raise _seed_data_missing() from None
    except DemoCapReached as reached:
        logger.info("Demo login refused: hourly cap reached")
        raise HTTPException(
            status_code=429,
            detail="Too many demo sessions",
            headers={"Retry-After": str(reached.retry_after)},
        ) from None
    start_session(response, user, settings, now)
    return UserInfo.of(tenant, user)


@router.post("/admin")
async def demo_admin(
    response: Response,
    settings: AppSettings,
    engine: Engine,
    claims: Annotated[SessionClaims | None, Depends(get_session_claims)],
) -> UserInfo:
    """Sign in as the shared demo admin, who can look around but not upload.

    The admin is scoped to the demo customer the visitor just was, so they review their own
    refund and no one else's (R30). The customer comes from the session cookie only: a demo
    admin pressing the button again keeps its customer, and any other session gets none.
    """
    now = datetime.now(UTC)
    try:
        tenant, admin = await get_demo_admin(engine)
    except SeedDataMissing:
        raise _seed_data_missing() from None
    customer = await _claimed_customer(engine, claims, admin, now)
    start_session(response, admin, settings, now, demo_customer=customer)
    return UserInfo.of(tenant, admin, can_return=customer is not None)


async def _claimed_customer(
    engine: Engine, claims: SessionClaims | None, admin: User, now: datetime
) -> User | None:
    """The live demo customer this visitor's current session points at, if any."""
    if claims is None or claims.tenant_id != admin.tenant_id:
        return None
    if claims.role is Role.CUSTOMER:
        customer_id: UUID | None = claims.sub
    elif claims.sub == admin.id:
        customer_id = claims.demo_customer_id  # keep it, but re-verify it
    else:
        return None
    if customer_id is None:
        return None
    return await find_live_demo_customer(engine, admin.tenant_id, customer_id, now)


@router.post("/back-to-customer")
async def back_to_customer(
    principal: Annotated[Principal, Depends(require_role(Role.ADMIN))],
    claims: Annotated[SessionClaims | None, Depends(get_session_claims)],
    response: Response,
    settings: AppSettings,
    engine: Engine,
) -> UserInfo:
    """Give a demo admin their customer session back ("Back to my chat")."""
    if claims is None or claims.demo_customer_id is None:
        raise HTTPException(status_code=403, detail="Not allowed")
    now = datetime.now(UTC)
    customer = await find_live_demo_customer(
        engine, principal.tenant_id, claims.demo_customer_id, now
    )
    if customer is None:
        raise not_authenticated()
    async with tenant_session(engine, principal.tenant_id) as session:
        tenant = await get_tenant(session, principal.tenant_id)
    if tenant is None:
        raise not_authenticated()
    start_session(response, customer, settings, now)
    return UserInfo.of(tenant, customer)
