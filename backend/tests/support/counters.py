"""Read and reset rate_counters from tests, as the owner (the table has no RLS)."""

from dataclasses import dataclass
from datetime import datetime

import psycopg


@dataclass(frozen=True)
class CounterRow:
    count: int
    tokens_reserved: int
    tokens_used: int


def reset_rate_counters(conn: psycopg.Connection) -> None:
    """Remove every counter, so limits and pools start empty."""
    conn.execute("DELETE FROM rate_counters")


def read_counter(
    conn: psycopg.Connection, *, scope: str, key: str, window: datetime
) -> CounterRow | None:
    """One counter row, or None when nothing was ever counted in that window."""
    row = conn.execute(
        "SELECT count, tokens_reserved, tokens_used FROM rate_counters"
        " WHERE scope = %s AND key = %s AND window_start = %s",
        (scope, key, window),
    ).fetchone()
    return None if row is None else CounterRow(*row)
