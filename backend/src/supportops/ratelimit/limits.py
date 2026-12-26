"""The per-client limits on top of the counters: chat messages per IP and sign-in attempts
per IP and per account (spec 04, R25, R40, R43).

Each limit counts in fixed windows (an hour, a UTC day). Both windows of one limit are counted
in one transaction, so a refusal by either one rolls back the other: a refused message never
uses up any allowance.
"""

import hashlib
import hmac
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.config import Settings
from supportops.db.session import transaction
from supportops.ratelimit.counters import (
    Scope,
    give_back,
    seconds_until,
    try_increment,
    window_start,
)

MINUTE = timedelta(minutes=1)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)


class LimitReached(Exception):
    """A limit refused this request; `retry_after` is the seconds until its window ends."""

    def __init__(self, retry_after: int) -> None:
        super().__init__(f"limit reached, retry after {retry_after}s")
        self.retry_after = retry_after


async def count_chat_message(
    engine: AsyncEngine, settings: Settings, *, ip_hash: str, now: datetime
) -> None:
    """Count one chat message from this client, or raise LimitReached without counting it.

    The hourly limit stops bursts and the daily one caps a whole day, so the free LLM budget
    can't be drained by one visitor (R40). Only the keyed IP hash is stored, never the address.
    """
    windows: list[tuple[Scope, timedelta, int]] = [
        ("chat_ip_hour", HOUR, settings.chat_messages_per_ip_per_hour),
        ("chat_ip_day", DAY, settings.chat_messages_per_ip_per_day),
    ]
    # Raising inside the block rolls the transaction back, so an earlier window's count goes too.
    async with transaction(engine) as session:
        for scope, length, limit in windows:
            window = window_start(now, length)
            counted = await try_increment(
                session, scope=scope, key=ip_hash, window=window, max_count=limit
            )
            if not counted:
                raise LimitReached(seconds_until(window + length, now))


async def count_conversation_poll(
    engine: AsyncEngine, settings: Settings, *, ip_hash: str, now: datetime
) -> None:
    """Count one history read from this client, or raise LimitReached (R34).

    Its own counter, not the chat's: the page polls while a refund waits for review, and those
    reads must neither drain a visitor's message allowance nor go unlimited. They cost no model
    call, so the limit is a per-minute guard against a runaway client, not a budget.
    """
    window = window_start(now, MINUTE)
    async with transaction(engine) as session:
        counted = await try_increment(
            session,
            scope="conversation_poll_ip_minute",
            key=ip_hash,
            window=window,
            max_count=settings.conversation_polls_per_ip_per_minute,
        )
        if not counted:
            raise LimitReached(seconds_until(window + MINUTE, now))


def account_key(slug: str, email: str, secret: str) -> str:
    """A keyed hash naming one account (tenant slug and email), so counters never store either.

    Normalised the way login looks them up, so "Admin@X" and "admin@x " count as one account.
    """
    account = f"{slug.strip().lower()}\n{email.strip().lower()}"
    return hmac.new(secret.encode(), account.encode(), hashlib.sha256).hexdigest()


async def reserve_login_attempt(
    engine: AsyncEngine, settings: Settings, *, ip_hash: str, account: str, now: datetime
) -> datetime:
    """Count one sign-in attempt for this IP and this account, or raise LimitReached.

    Called before the tenant lookup and the password check: a refused attempt costs no Argon2,
    and parallel attempts can't all pass, because each must win a count first (R43). Returns
    the window, so a successful login can give its count back.
    """
    length = timedelta(minutes=settings.login_window_minutes)
    window = window_start(now, length)
    limits: list[tuple[Scope, str, int]] = [
        ("login_ip", ip_hash, settings.login_failures_per_ip),
        ("login_account", account, settings.login_failures_per_account),
    ]
    async with transaction(engine) as session:
        for scope, key, limit in limits:
            if not await try_increment(
                session, scope=scope, key=key, window=window, max_count=limit
            ):
                raise LimitReached(seconds_until(window + length, now))
    return window


async def give_back_login_attempt(
    engine: AsyncEngine, *, ip_hash: str, account: str, window: datetime
) -> None:
    """Return a successful login's count, so only failures stay counted (R43)."""
    async with transaction(engine) as session:
        await give_back(session, scope="login_ip", key=ip_hash, window=window)
        await give_back(session, scope="login_account", key=account, window=window)
