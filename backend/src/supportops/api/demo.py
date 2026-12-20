"""One-click demo login routes (R26, R28-R30)."""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response

from supportops.api.auth import AppSettings, Engine, UserInfo, start_session
from supportops.config import Settings
from supportops.demo.client_ip import client_ip, hash_ip
from supportops.demo.login import (
    DemoCapReached,
    SeedDataMissing,
    create_demo_session_user,
    get_demo_admin,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/demo", tags=["demo"])


def _hashed_client_ip(request: Request, settings: Settings) -> str:
    """The only form in which an address leaves this module (R31)."""
    if settings.ip_hash_secret is None:  # Settings always fills it in (R40)
        raise RuntimeError("IP_HASH_SECRET is missing")
    ip = client_ip(request, settings.trusted_proxy_count)
    return hash_ip(ip, settings.ip_hash_secret.get_secret_value())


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
            ip_hash=_hashed_client_ip(request, settings),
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
async def demo_admin(response: Response, settings: AppSettings, engine: Engine) -> UserInfo:
    """Sign in as the shared demo admin, who can look around but not upload."""
    try:
        tenant, admin = await get_demo_admin(engine)
    except SeedDataMissing:
        raise _seed_data_missing() from None
    start_session(response, admin, settings, datetime.now(UTC))
    return UserInfo.of(tenant, admin)
