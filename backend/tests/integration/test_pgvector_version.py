"""pgvector must be 0.8.0 or newer: iterative index scans arrived in 0.8.0 (AC5, R8)."""

import psycopg
import pytest

pytestmark = pytest.mark.integration


def version_tuple(version: str) -> tuple[int, ...]:
    """Compare versions as numbers: as strings, "0.10.0" would sort below "0.8.0"."""
    return tuple(int(part) for part in version.split("."))


def test_version_tuple_compares_numerically() -> None:
    assert version_tuple("0.10.0") > version_tuple("0.8.0")


# AC5
def test_pgvector_supports_iterative_index_scans(owner_conn: psycopg.Connection) -> None:
    row = owner_conn.execute(
        "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
    ).fetchone()

    assert row is not None
    assert version_tuple(row[0]) >= (0, 8, 0)
