"""Liveness/readiness endpoint used by the frontend, CI and Render's health check."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from supportops.db.engine import get_engine, ping

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

# Render's health check times out after 5 s (R25). 4 s overall sits above the engine's 3 s
# connect_timeout and still leaves headroom, so /health always answers 200 in time.
PING_TIMEOUT_SECONDS = 4

DbStatus = Literal["ok", "error", "not_configured"]
DbCheck = Callable[[], Awaitable[DbStatus]]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    db: DbStatus


async def check_db() -> DbStatus:
    """Report whether the database answers, without leaking error details to the client."""
    try:
        # Building the engine parses DATABASE_URL, so a malformed URL raises here: it must be
        # a "db": "error", not a 500 (Render would mark the whole service down).
        engine = get_engine()
    except Exception:
        logger.exception("Health check: could not create the database engine")
        return "error"
    if engine is None:
        return "not_configured"
    try:
        # Belt and braces over connect_timeout: a health probe must answer even if the DB hangs
        # mid-query (Render marks the service down if /health itself times out).
        async with asyncio.timeout(PING_TIMEOUT_SECONDS):
            await ping(engine)
    except Exception:
        logger.exception("Health check: database ping failed")
        return "error"
    return "ok"


def get_db_check() -> DbCheck:
    """Dependency seam: tests override this to fake the DB result without a database."""
    return check_db


@router.get("/health")
async def health(db_check: Annotated[DbCheck, Depends(get_db_check)]) -> HealthResponse:
    """Always 200 while the process is up; `db` tells callers whether Postgres is reachable."""
    return HealthResponse(status="ok", db=await db_check())
