"""Reserve, release and settle tokens in a model's daily pool (spec 04, R26-R28; ADR-0018).

Every call reserves its worst case before it is sent, so concurrent turns can't overshoot a
pool. Afterwards the reservation is settled with the real usage, or released if nothing came
back. The request count is never given back: a failed request probably counted at the provider.
No LangChain imports.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.db.session import transaction
from supportops.llm.pools import Pool
from supportops.ratelimit.counters import (
    release_tokens,
    seconds_until,
    settle_tokens,
    try_increment,
    window_start,
)

DAY = timedelta(days=1)
SCOPE: Final = "llm_model_day"


@dataclass(frozen=True)
class Reservation:
    """Tokens held in one pool's window until the call settles or releases them."""

    pool: Pool
    window: datetime
    tokens: int


async def reserve(
    engine: AsyncEngine, pool: Pool, *, tokens: int, now: datetime
) -> Reservation | None:
    """Count one request and hold `tokens` in today's window; None if the pool is full."""
    window = window_start(now, DAY)
    async with transaction(engine) as session:
        counted = await try_increment(
            session,
            scope=SCOPE,
            key=pool.key,
            window=window,
            max_count=pool.daily_request_cap,
            tokens=tokens,
            max_tokens=pool.daily_token_cap,
        )
    return Reservation(pool=pool, window=window, tokens=tokens) if counted else None


async def release(engine: AsyncEngine, reservation: Reservation) -> None:
    """Give the reservation's tokens back; the request count stays."""
    async with transaction(engine) as session:
        await release_tokens(
            session,
            scope=SCOPE,
            key=reservation.pool.key,
            window=reservation.window,
            tokens=reservation.tokens,
        )


async def settle(engine: AsyncEngine, reservation: Reservation, *, used: int) -> None:
    """Replace the reservation with the tokens the call really used."""
    async with transaction(engine) as session:
        await settle_tokens(
            session,
            scope=SCOPE,
            key=reservation.pool.key,
            window=reservation.window,
            reserved=reservation.tokens,
            used=used,
        )


async def chain_has_room(
    engine: AsyncEngine, pools: list[Pool], *, tokens: int, now: datetime
) -> bool:
    """True if at least one pool could take one more call of `tokens` today.

    A cheap read before a turn starts, so a customer gets a clean 429 instead of a stream that
    ends in an error. It doesn't reserve: the chain's own reservations still decide.
    """
    usage = await _usage_today(engine, pools, now)
    for pool in pools:
        count, held = usage.get(pool.key, (0, 0))
        if count + 1 <= pool.daily_request_cap and held + tokens <= pool.daily_token_cap:
            return True
    return False


async def pool_usage(engine: AsyncEngine, pool: Pool, *, now: datetime) -> tuple[int, int]:
    """Today's requests and tokens (reserved + used) in one pool: for the eval's quota warning
    before it spends the demo's primary pool."""
    return (await _usage_today(engine, [pool], now)).get(pool.key, (0, 0))


async def _usage_today(
    engine: AsyncEngine, pools: list[Pool], now: datetime
) -> dict[str, tuple[int, int]]:
    window = window_start(now, DAY)
    async with transaction(engine) as session:
        rows = await session.execute(
            text(
                "SELECT key, count, tokens_reserved + tokens_used FROM rate_counters"
                " WHERE scope = :scope AND window_start = :window AND key = ANY(:keys)"
            ),
            {"scope": SCOPE, "window": window, "keys": [pool.key for pool in pools]},
        )
        return {key: (count, held) for key, count, held in rows}


def seconds_until_next_utc_day(now: datetime) -> int:
    """Seconds to the next UTC midnight, when every daily pool starts again (`Retry-After`)."""
    return seconds_until(window_start(now, DAY) + DAY, now)
