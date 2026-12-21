"""The current time, behind a dependency so tests can freeze it."""

from collections.abc import Callable
from datetime import UTC, datetime

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime (rate windows are UTC)."""
    return datetime.now(UTC)


def get_clock() -> Clock:
    """FastAPI dependency: routes ask for a clock instead of calling datetime.now().

    Tests override it with a function returning a fixed time, so limits that reset at the
    end of an hour or a UTC day can be checked without waiting.
    """
    return utc_now
