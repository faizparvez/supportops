"""tenants, users, orders and order_items, with forced RLS and the app role's grants.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "supportops_app"
TENANT_TABLES = ("users", "orders", "order_items")

# RLS is worthless if the app's role can skip it, so refuse to create the tables at all (R8).
# PL/pgSQL rather than Python, so it also runs under `alembic upgrade --sql`.
# pg_has_role(MEMBER) is true for the role itself and for every role it can SET ROLE to.
CHECK_APP_ROLE = """
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'supportops_app') THEN
    RAISE EXCEPTION 'Role supportops_app does not exist. Create it with SQL, not in the Neon Console: see "Production database setup" in README.md.';
  END IF;
  IF EXISTS (
    SELECT FROM pg_roles
    WHERE (rolsuper OR rolbypassrls) AND pg_has_role('supportops_app', oid, 'MEMBER')
  ) THEN
    RAISE EXCEPTION 'Role supportops_app can bypass row-level security. Run: ALTER ROLE supportops_app NOSUPERUSER NOBYPASSRLS. If it was made in the Neon Console it belongs to neon_superuser: drop it and create it again with SQL.';
  END IF;
END
$$
"""  # noqa: E501 - one line per message, so it reads well in the terminal

# The setting is NULL on a new connection and '' on a reused one, after a transaction-local value
# ends. NULLIF turns both into NULL, which equals no tenant: no rows, and inserts are refused (R6).
CURRENT_TENANT = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def uuid_pk() -> sa.Column[object]:
    return sa.Column("id", sa.Uuid(), nullable=False)


def timestamp(name: str, *, nullable: bool = False) -> sa.Column[object]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    """Create the tables, then lock them down before the app role gets any access."""
    op.execute(CHECK_APP_ROLE)

    op.create_table(
        "tenants",
        uuid_pk(),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column(
            "settings",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
        sa.UniqueConstraint("slug", name="uq_tenants_slug"),
    )

    op.create_table(
        "users",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("password_hash", sa.String(), nullable=True),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("is_demo", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("can_upload", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        timestamp("expires_at", nullable=True),
        sa.Column("ip_hash", sa.String(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_users_tenant"),
        # Target of the composite foreign key on orders (R4).
        sa.UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id_id"),
        sa.UniqueConstraint("tenant_id", "email", name="uq_users_tenant_id_email"),
        sa.CheckConstraint("role IN ('admin', 'customer')", name=op.f("ck_users_role")),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
    )
    op.create_index(
        "ix_users_demo_signups",
        "users",
        ["tenant_id", "ip_hash", "created_at"],
        postgresql_where=sa.text("ip_hash IS NOT NULL"),
    )
    op.create_index(
        "ix_users_demo_expiry",
        "users",
        ["tenant_id", "expires_at"],
        postgresql_where=sa.text("is_demo"),
    )

    op.create_table(
        "orders",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("order_number", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        timestamp("placed_at"),
        timestamp("delivered_at", nullable=True),
        sa.Column("total_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_orders"),
        # Foreign-key checks bypass RLS, so the tenant has to be part of the key itself (R4).
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_orders_customer",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("tenant_id", "id", name="uq_orders_tenant_id_id"),
        sa.UniqueConstraint(
            "tenant_id", "customer_id", "order_number", name="uq_orders_customer_number"
        ),
        sa.CheckConstraint(
            "status IN ('processing', 'shipped', 'delivered', 'cancelled', 'returned')",
            name=op.f("ck_orders_status"),
        ),
        sa.CheckConstraint("total_cents >= 0", name=op.f("ck_orders_total_cents")),
    )

    op.create_table(
        "order_items",
        uuid_pk(),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("sku", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("size", sa.String(), nullable=True),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.Column("final_sale", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_order_items"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_order_items_order",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("qty > 0", name=op.f("ck_order_items_qty")),
        sa.CheckConstraint("price_cents >= 0", name=op.f("ck_order_items_price_cents")),
    )
    op.create_index("ix_order_items_order", "order_items", ["tenant_id", "order_id"])

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # Without FORCE, the table owner would skip the policy.
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_isolation ON {table}"
            f" USING (tenant_id = {CURRENT_TENANT})"
            f" WITH CHECK (tenant_id = {CURRENT_TENANT})"
        )

    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON tenants TO {APP_ROLE}")
    # No TRUNCATE: it ignores RLS.
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {', '.join(TENANT_TABLES)} TO {APP_ROLE}")


def downgrade() -> None:
    """Drop everything, children first. Policies, indexes and table grants go with the tables."""
    for table in ("order_items", "orders", "users", "tenants"):
        op.drop_table(table)
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
