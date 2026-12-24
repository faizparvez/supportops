"""conversations, messages, llm_calls (forced RLS) and rate_counters (no tenant, no RLS).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "supportops_app"
TENANT_TABLES = ("conversations", "messages", "llm_calls")

# Same constant as 0002 and 0003: NULL and '' both mean "no tenant", so no rows and no inserts.
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def uuid_pk() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), nullable=False)


def created_now(name: str) -> sa.Column[object]:
    return sa.Column(
        name, sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    """Create the four tables, lock the tenant ones down, then grant the app role."""
    op.create_table(
        "conversations",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("intent_last", sa.String(), nullable=True),
        created_now("created_at"),
        created_now("updated_at"),
        sa.PrimaryKeyConstraint("id", name="pk_conversations"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_conversations_tenant"),
        # Target of the composite foreign keys on messages and llm_calls (R2).
        sa.UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        # Foreign-key checks bypass RLS, so the tenant is part of the key (R2).
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_customer",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'awaiting_approval', 'escalated', 'closed')",
            name=op.f("ck_conversations_status"),
        ),
    )
    op.create_index(
        "ix_conversations_tenant_customer",
        "conversations",
        ["tenant_id", "customer_id", "created_at"],
    )

    op.create_table(
        "messages",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("content", sa.String(), nullable=False),
        sa.Column(
            "citations", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        created_now("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_messages"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_messages_conversation",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "role IN ('user', 'assistant', 'system_event')", name=op.f("ck_messages_role")
        ),
        sa.CheckConstraint(
            "latency_ms IS NULL OR latency_ms >= 0", name=op.f("ck_messages_latency_ms")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(citations) = 'array'", name=op.f("ck_messages_citations_array")
        ),
    )
    op.create_index(
        "ix_messages_tenant_conversation_created",
        "messages",
        ["tenant_id", "conversation_id", "created_at"],
    )

    op.create_table(
        "llm_calls",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=True),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("usage_reported", sa.Boolean(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("fallback_used", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        created_now("created_at"),
        sa.PrimaryKeyConstraint("id", name="pk_llm_calls"),
        # conversation_id can be NULL, and MATCH SIMPLE then skips the composite key.
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_llm_calls_tenant"),
        # Only conversation_id is cleared; the row and its tenant stay for cost (PostgreSQL 15+).
        sa.ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_llm_calls_conversation",
            ondelete="SET NULL (conversation_id)",
        ),
        sa.CheckConstraint(
            "status IN ('ok', 'error', 'refused')", name=op.f("ck_llm_calls_status")
        ),
        sa.CheckConstraint("role IN ('answer')", name=op.f("ck_llm_calls_role")),
        sa.CheckConstraint("prompt_tokens >= 0", name=op.f("ck_llm_calls_prompt_tokens")),
        sa.CheckConstraint("completion_tokens >= 0", name=op.f("ck_llm_calls_completion_tokens")),
    )
    op.create_index("ix_llm_calls_tenant_created", "llm_calls", ["tenant_id", "created_at"])
    # Keeps the SET NULL cascade from scanning the table.
    op.create_index(
        "ix_llm_calls_tenant_conversation", "llm_calls", ["tenant_id", "conversation_id"]
    )

    # No tenant_id and no RLS (R24): keys are pool names or keyed hashes, never tenant data.
    op.create_table(
        "rate_counters",
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("tokens_reserved", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("tokens_used", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        created_now("updated_at"),
        sa.PrimaryKeyConstraint("scope", "key", "window_start", name="pk_rate_counters"),
        sa.CheckConstraint(
            "scope IN ('llm_model_day', 'chat_ip_hour', 'chat_ip_day', 'login_ip',"
            " 'login_account')",
            name=op.f("ck_rate_counters_scope"),
        ),
        sa.CheckConstraint("count >= 0", name=op.f("ck_rate_counters_count")),
        # A double release fails loudly instead of creating budget.
        sa.CheckConstraint("tokens_reserved >= 0", name=op.f("ck_rate_counters_tokens_reserved")),
        sa.CheckConstraint("tokens_used >= 0", name=op.f("ck_rate_counters_tokens_used")),
    )
    op.create_index("ix_rate_counters_window", "rate_counters", ["window_start"])

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # Without FORCE, the table owner would skip the policy.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            f" USING (tenant_id = {CURRENT_TENANT})"
            f" WITH CHECK (tenant_id = {CURRENT_TENANT})"
        )

    # No TRUNCATE: it ignores RLS, and on rate_counters it would reset every limit.
    tables = ", ".join((*TENANT_TABLES, "rate_counters"))
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {tables} TO {APP_ROLE}")


def downgrade() -> None:
    """Drop the four tables, children first; policies, indexes and grants go with them."""
    for table in ("rate_counters", "llm_calls", "messages", "conversations"):
        op.drop_table(table)
