"""SQLAlchemy models for M1's four tables (spec 02, "Data changes").

The migration is the source of truth for RLS and grants, which models can't express.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Shared metadata; the naming convention keeps constraint names predictable in migrations."""

    metadata = MetaData(
        naming_convention={
            "pk": "pk_%(table_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
        }
    )
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012 - SQLAlchemy API


class Tenant(Base):
    """A business using the platform. Has no RLS, because it is how a tenant is found (R7)."""

    __tablename__ = "tenants"
    __table_args__ = (UniqueConstraint("slug", name="uq_tenants_slug"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str]
    slug: Mapped[str]
    # Readable by every tenant's requests, so it must never hold a secret.
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class User(Base):
    """An admin or a customer of one tenant, including short-lived demo customers."""

    __tablename__ = "users"
    __table_args__ = (
        # Looks redundant next to the primary key, but composite foreign keys need it (R4).
        UniqueConstraint("tenant_id", "id", name="uq_users_tenant_id_id"),
        UniqueConstraint("tenant_id", "email", name="uq_users_tenant_id_email"),
        CheckConstraint("role IN ('admin', 'customer')", name="role"),
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        Index(
            "ix_users_demo_signups",
            "tenant_id",
            "ip_hash",
            "created_at",
            postgresql_where=text("ip_hash IS NOT NULL"),
        ),
        Index(
            "ix_users_demo_expiry",
            "tenant_id",
            "expires_at",
            postgresql_where=text("is_demo"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_users_tenant"))
    email: Mapped[str]
    # Null for demo users, who never log in with a password.
    password_hash: Mapped[str | None]
    role: Mapped[str]
    is_demo: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    can_upload: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    expires_at: Mapped[datetime | None]
    # Keyed hash of the client IP, set only for demo customers (R31).
    ip_hash: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Order(Base):
    """A customer's order. The composite key means its customer is always in the same tenant."""

    __tablename__ = "orders"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_orders_customer",
            ondelete="CASCADE",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_orders_tenant_id_id"),
        # Per customer, not per tenant: every demo customer gets the same sample numbers (R27).
        UniqueConstraint(
            "tenant_id", "customer_id", "order_number", name="uq_orders_customer_number"
        ),
        CheckConstraint(
            "status IN ('processing', 'shipped', 'delivered', 'cancelled', 'returned')",
            name="status",
        ),
        CheckConstraint("total_cents >= 0", name="total_cents"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    order_number: Mapped[str]
    status: Mapped[str]
    placed_at: Mapped[datetime]
    delivered_at: Mapped[datetime | None]
    total_cents: Mapped[int]
    currency: Mapped[str]

    # lazy="raise": a forgotten eager load fails clearly instead of needing async I/O mid-access.
    items: Mapped[list["OrderItem"]] = relationship(lazy="raise", order_by="OrderItem.sku")


class OrderItem(Base):
    """One line of an order."""

    __tablename__ = "order_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_order_items_order",
            ondelete="CASCADE",
        ),
        Index("ix_order_items_order", "tenant_id", "order_id"),
        CheckConstraint("qty > 0", name="qty"),
        CheckConstraint("price_cents >= 0", name="price_cents"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    order_id: Mapped[UUID]
    sku: Mapped[str]
    name: Mapped[str]
    size: Mapped[str | None]
    qty: Mapped[int]
    price_cents: Mapped[int]
    final_sale: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
