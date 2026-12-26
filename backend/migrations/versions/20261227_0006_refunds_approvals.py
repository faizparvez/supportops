"""refunds and approvals (forced RLS): the mock refund and the human decision about it.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-27
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "supportops_app"
TENANT_TABLES = ("refunds", "approvals")

# Same constant as 0002 to 0005: NULL and '' both mean "no tenant", so no rows and no inserts.
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def now_column(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    """Create both tables and the one-open-refund index, lock them down, grant the app role."""
    op.create_table(
        "refunds",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("mock", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        now_column("created_at"),
        now_column("updated_at"),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_refunds"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_refunds_tenant"),
        # Foreign-key checks bypass RLS, so the tenant is part of every key.
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_refunds_order",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_refunds_conversation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_refunds_customer",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_refunds_amount_positive")),
        sa.CheckConstraint("char_length(reason) <= 500", name=op.f("ck_refunds_reason_length")),
        sa.CheckConstraint(
            "status IN ('requested', 'approved', 'rejected', 'executed')",
            name=op.f("ck_refunds_status"),
        ),
        # R16: the AI can never move money. Every refund is a mock, and the database says so.
        sa.CheckConstraint("mock", name=op.f("ck_refunds_mock")),
        sa.CheckConstraint(
            "executed_at IS NULL OR status = 'executed'", name=op.f("ck_refunds_executed_at")
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_refunds_tenant_id_id"),
    )
    # R19: at most one live refund per order, across all conversations. A rejected refund falls
    # outside the index, so the customer may ask again.
    op.create_index(
        "uq_refunds_one_open",
        "refunds",
        ["tenant_id", "order_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('requested', 'approved', 'executed')"),
    )

    op.create_table(
        "approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("refund_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("policy_result", postgresql.JSONB(), nullable=False),
        sa.Column("prior_status", sa.String(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_reason", sa.String(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome_message_id", sa.Uuid(), nullable=True),
        now_column("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_approvals"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_approvals_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "refund_id"],
            ["refunds.tenant_id", "refunds.id"],
            name="fk_approvals_refund",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_approvals_conversation",
            ondelete="CASCADE",
        ),
        # MATCH SIMPLE (the default): a NULL decided_by skips the check, a set one must be a
        # user of the same tenant.
        sa.ForeignKeyConstraint(
            ["tenant_id", "decided_by"],
            ["users.tenant_id", "users.id"],
            name="fk_approvals_decided_by",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected')", name=op.f("ck_approvals_status")
        ),
        sa.CheckConstraint(
            "prior_status IN ('active', 'escalated')", name=op.f("ck_approvals_prior_status")
        ),
        sa.CheckConstraint(
            "char_length(decision_reason) <= 500", name=op.f("ck_approvals_decision_reason_length")
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (decided_by IS NULL AND decided_at IS NULL)",
            name=op.f("ck_approvals_decided_together"),
        ),
        sa.CheckConstraint(
            "(completed_at IS NULL) = (outcome_message_id IS NULL)",
            name=op.f("ck_approvals_outcome_with_completion"),
        ),
        sa.CheckConstraint(
            "completed_at IS NULL OR status <> 'pending'",
            name=op.f("ck_approvals_completed_is_decided"),
        ),
        # One approval per refund: a replayed insert finds it instead of adding a second.
        sa.UniqueConstraint("refund_id", name="uq_approvals_refund_id"),
    )
    op.create_index(
        "ix_approvals_tenant_completed_created",
        "approvals",
        ["tenant_id", "completed_at", "created_at"],
    )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # Without FORCE, the table owner would skip the policy.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            f" USING (tenant_id = {CURRENT_TENANT})"
            f" WITH CHECK (tenant_id = {CURRENT_TENANT})"
        )
    # No TRUNCATE: it ignores RLS.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TENANT_TABLES)} TO {APP_ROLE}")


def downgrade() -> None:
    """Drop approvals first (it references refunds), then refunds."""
    op.drop_table("approvals")
    op.drop_table("refunds")
