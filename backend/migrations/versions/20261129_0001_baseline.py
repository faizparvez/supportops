"""baseline: empty first revision so later migrations have a root.

Revision ID: 0001
Revises:
Create Date: 2026-11-29
"""

from collections.abc import Sequence

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No schema yet; tables arrive in M1."""


def downgrade() -> None:
    """Nothing to undo."""
