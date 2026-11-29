"""Liveness/readiness endpoint used by the frontend, CI and Render's health check."""

import logging
from collections.abc import Awaitable, Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from supportops.db.engine import get_engine, ping

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

DbStatus = Literal["ok", "error", "not_configured"]
DbCheck = Callable[[], Awaitable[DbStatus]]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    db: DbStatus


async def check_db() -> DbStatus:
    """Report whether the database answers, without leaking error details to the client."""
    engine = get_engine()
    if engine is None:
        return "not_configured"
    try:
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
