"""The one atomic upsert behind every limit, and the small updates around it (spec 04, R24, R25).

`rate_counters` holds no tenant data (keys are pool names or keyed hashes), so this lives
outside `db/repositories`, runs in `transaction(engine)` with no tenant set, and has no RLS.
"""

import math
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

Scope = Literal[
    "llm_model_day",
    "chat_ip_hour",
    "chat_ip_day",
    "login_ip",
    "login_account",
    "conversation_poll_ip_minute",
]

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# ON CONFLICT DO UPDATE locks the row and checks the WHERE against the latest committed version,
# so concurrent callers can't overshoot. No row returned means the limit was reached.
_TRY_INCREMENT = text(
    """
    INSERT INTO rate_counters AS rc (scope, key, window_start, count, tokens_reserved)
    VALUES (:scope, :key, :window, 1, :tokens)
    ON CONFLICT (scope, key, window_start) DO UPDATE
      SET count = rc.count + 1,
          tokens_reserved = rc.tokens_reserved + EXCLUDED.tokens_reserved,
          updated_at = now()
      WHERE rc.count + 1 <= :max_count
        AND (CAST(:max_tokens AS bigint) IS NULL
             OR rc.tokens_reserved + rc.tokens_used + EXCLUDED.tokens_reserved <= :max_tokens)
    RETURNING rc.count
    """
)


def window_start(now: datetime, length: timedelta) -> datetime:
    """The start of the window `now` falls in: floored to `length` since the Unix epoch, in UTC.

    Fixed windows (not sliding) keep every limit one row per key, reset at predictable times
    (on the hour, at UTC midnight) that `Retry-After` can name.
    """
    elapsed = now.astimezone(UTC) - _EPOCH
    return _EPOCH + (elapsed // length) * length


def seconds_until(end: datetime, now: datetime) -> int:
    """Whole seconds to wait for `end`, rounded up and at least 1, for a `Retry-After` header."""
    return max(1, math.ceil((end - now).total_seconds()))


async def try_increment(
    session: AsyncSession,
    *,
    scope: Scope,
    key: str,
    window: datetime,
    max_count: int,
    tokens: int = 0,
    max_tokens: int | None = None,
) -> bool:
    """Count one more use (and reserve `tokens`) if it stays within the limits; True if counted.

    The insert branch of the upsert skips the WHERE, so a first use that would already be over
    a limit is refused here, before the statement runs.
    """
    if max_count < 1 or (max_tokens is not None and tokens > max_tokens):
        return False
    result = await session.execute(
        _TRY_INCREMENT,
        {
            "scope": scope,
            "key": key,
            "window": window,
            "tokens": tokens,
            "max_count": max_count,
            "max_tokens": max_tokens,
        },
    )
    return result.first() is not None


async def release_tokens(
    session: AsyncSession, *, scope: Scope, key: str, window: datetime, tokens: int
) -> None:
    """Return a reservation's tokens; the request count stays (it probably reached the provider).

    Releasing twice drives `tokens_reserved` below 0 and fails the table's check constraint.
    """
    await session.execute(
        text(
            "UPDATE rate_counters SET tokens_reserved = tokens_reserved - :tokens,"
            " updated_at = now()"
            " WHERE scope = :scope AND key = :key AND window_start = :window"
        ),
        {"scope": scope, "key": key, "window": window, "tokens": tokens},
    )


async def settle_tokens(
    session: AsyncSession,
    *,
    scope: Scope,
    key: str,
    window: datetime,
    reserved: int,
    used: int,
) -> None:
    """Replace a reservation with the tokens the call really used, in one statement."""
    await session.execute(
        text(
            "UPDATE rate_counters SET tokens_reserved = tokens_reserved - :reserved,"
            " tokens_used = tokens_used + :used, updated_at = now()"
            " WHERE scope = :scope AND key = :key AND window_start = :window"
        ),
        {"scope": scope, "key": key, "window": window, "reserved": reserved, "used": used},
    )


async def give_back(session: AsyncSession, *, scope: Scope, key: str, window: datetime) -> None:
    """Undo one count (a successful login gives its attempt back); never goes below 0."""
    await session.execute(
        text(
            "UPDATE rate_counters SET count = count - 1, updated_at = now()"
            " WHERE scope = :scope AND key = :key AND window_start = :window AND count > 0"
        ),
        {"scope": scope, "key": key, "window": window},
    )


async def prune(session: AsyncSession, *, before: datetime) -> int:
    """Delete windows that started before `before` and return how many; run by demo cleanup."""
    result = await session.execute(
        text("DELETE FROM rate_counters WHERE window_start < :before"), {"before": before}
    )
    return int(result.rowcount)  # type: ignore[attr-defined]
