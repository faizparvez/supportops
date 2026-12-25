"""Liveness/readiness endpoint used by the frontend, CI and the deploy script's health gate."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from supportops.db.engine import Database, ping

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])

# The deploy script's probe waits 6 s per request (spec 05). This 4 s bound, not the engine's
# 10 s connect_timeout, caps the answer: while a cold Neon wakes, /health says "db": "error"
# in time and the probe asks again.
PING_TIMEOUT_SECONDS = 4

DbStatus = Literal["ok", "error", "not_configured"]
DbCheck = Callable[[], Awaitable[DbStatus]]


class HealthResponse(BaseModel):
    status: Literal["ok"]
    db: DbStatus


async def check_db(database: Database) -> DbStatus:
    """Report whether the database answers, without leaking error details to the client."""
    if database.config_error:
        # Already logged at startup. It must be a "db": "error", not a 500: /health always
        # answers 200 with a db field (ADR-0023's contract).
        return "error"
    if database.engine is None:
        return "not_configured"
    try:
        # Shorter than connect_timeout on purpose: a health probe must answer even if the DB is
        # slow to wake or hangs mid-query (the deploy probe would time out and could roll back a
        # good image).
        async with asyncio.timeout(PING_TIMEOUT_SECONDS):
            await ping(database.engine)
    except Exception:
        logger.exception("Health check: database ping failed")
        return "error"
    return "ok"


def get_db_check(request: Request) -> DbCheck:
    """Dependency seam: tests override this to fake the DB result without a database."""
    return partial(check_db, request.app.state.database)


@router.get("/health")
async def health(db_check: Annotated[DbCheck, Depends(get_db_check)]) -> HealthResponse:
    """Always 200 while the process is up; `db` tells callers whether Postgres is reachable."""
    return HealthResponse(status="ok", db=await db_check())
