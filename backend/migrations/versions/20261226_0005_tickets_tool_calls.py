"""tickets and tool_calls (forced RLS), and two widened checks for the graph's new rows.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "supportops_app"
TENANT_TABLES = ("tickets", "tool_calls")

# Same constant as 0002 to 0004: NULL and '' both mean "no tenant", so no rows and no inserts.
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"

NARROW_ROLE = "role IN ('answer')"
WIDE_ROLE = "role IN ('answer', 'classifier', 'order_agent', 'collect_details')"
NARROW_SCOPE = (
    "scope IN ('llm_model_day', 'chat_ip_hour', 'chat_ip_day', 'login_ip', 'login_account')"
)
WIDE_SCOPE = (
    "scope IN ('llm_model_day', 'chat_ip_hour', 'chat_ip_day', 'login_ip', 'login_account',"
    " 'conversation_poll_ip_minute')"
)


def created_now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    """Create the two tables, lock them down, grant the app role, widen the two checks."""
    op.create_table(
        "tickets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("summary", sa.String(), nullable=False),
        sa.Column("transcript", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'open'"), nullable=False),
        created_now("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_tickets"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_tickets_tenant"),
        # Foreign-key checks bypass RLS, so the tenant is part of both keys.
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_tickets_conversation",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_tickets_customer",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "category IN ('complaint', 'human_request', 'refund_request')",
            name=op.f("ck_tickets_category"),
        ),
        sa.CheckConstraint("char_length(summary) <= 500", name=op.f("ck_tickets_summary_length")),
        sa.CheckConstraint("status IN ('open', 'closed')", name=op.f("ck_tickets_status")),
        # R9: a node that replays after a resume finds its ticket instead of filing a second one.
        sa.UniqueConstraint(
            "tenant_id", "conversation_id", "category", name="uq_tickets_conversation_category"
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_tickets_tenant_id_id"),
    )

    op.create_table(
        "tool_calls",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("tool_name", sa.String(), nullable=False),
        sa.Column("args", postgresql.JSONB(), nullable=False),
        sa.Column("result_summary", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        created_now("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_tool_calls"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_tool_calls_tenant"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_tool_calls_conversation",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "tool_name IN ('lookup_order', 'list_orders', 'create_ticket', 'request_refund',"
            " 'execute_mock_refund')",
            name=op.f("ck_tool_calls_tool_name"),
        ),
        sa.CheckConstraint("jsonb_typeof(args) = 'object'", name=op.f("ck_tool_calls_args_object")),
        sa.CheckConstraint(
            "char_length(result_summary) <= 500", name=op.f("ck_tool_calls_result_summary_length")
        ),
        sa.CheckConstraint(
            "status IN ('ok', 'error', 'refused')", name=op.f("ck_tool_calls_status")
        ),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_tool_calls_latency_ms")),
    )
    op.create_index(
        "ix_tool_calls_tenant_conversation_created",
        "tool_calls",
        ["tenant_id", "conversation_id", "created_at"],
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

    # Widen the two checks that the graph's new rows would break (R13, R34).
    op.drop_constraint(op.f("ck_llm_calls_role"), "llm_calls", type_="check")
    op.create_check_constraint(op.f("ck_llm_calls_role"), "llm_calls", WIDE_ROLE)
    op.drop_constraint(op.f("ck_rate_counters_scope"), "rate_counters", type_="check")
    op.create_check_constraint(op.f("ck_rate_counters_scope"), "rate_counters", WIDE_SCOPE)


def downgrade() -> None:
    """Drop the two tables and restore the narrow checks as NOT VALID.

    NOT VALID keeps the checks for new rows but does not re-test existing ones, so rows written
    with the new roles and scopes stay and the downgrade cannot fail (expand-only).
    """
    op.drop_table("tool_calls")
    op.drop_table("tickets")
    op.drop_constraint(op.f("ck_llm_calls_role"), "llm_calls", type_="check")
    op.execute(
        f"ALTER TABLE llm_calls ADD CONSTRAINT ck_llm_calls_role CHECK ({NARROW_ROLE}) NOT VALID"
    )
    op.drop_constraint(op.f("ck_rate_counters_scope"), "rate_counters", type_="check")
    op.execute(
        f"ALTER TABLE rate_counters ADD CONSTRAINT ck_rate_counters_scope"
        f" CHECK ({NARROW_SCOPE}) NOT VALID"
    )
