"""Two tenants with deliberately matching data, inserted with plain SQL as the owner role.

Both tenants share an email address, an IP hash and order numbers. A query that forgets its
tenant filter therefore finds the other tenant's row too, instead of passing by luck.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from psycopg import sql

TENANT_TABLES = ("users", "orders", "order_items")
SHARED_EMAIL = "sam@customer.example"
SHARED_IP_HASH = "f" * 64


@dataclass(frozen=True)
class SeededOrder:
    """One order and the ID of its single item."""

    id: UUID
    item_id: UUID


@dataclass(frozen=True)
class SeededUser:
    """A user and their orders, oldest first."""

    id: UUID
    email: str
    created_at: datetime
    orders: tuple[SeededOrder, ...]


@dataclass(frozen=True)
class SeededTenant:
    """One tenant: two kinds of customer, regular and expired demo."""

    id: UUID
    slug: str
    customers: tuple[SeededUser, ...]
    expired_demo: SeededUser

    @property
    def users(self) -> tuple[SeededUser, ...]:
        return (*self.customers, self.expired_demo)

    def ids(self, table: str) -> set[UUID]:
        """Every ID this tenant has in one RLS table."""
        orders = [order for user in self.users for order in user.orders]
        return {
            "users": {user.id for user in self.users},
            "orders": {order.id for order in orders},
            "order_items": {order.item_id for order in orders},
        }[table]


@dataclass(frozen=True)
class TwoTenants:
    """Tenant A has customers A1 and A2; tenant B has B1. `now` is when they were inserted."""

    a: SeededTenant
    b: SeededTenant
    now: datetime = field(compare=False)

    @property
    def a1(self) -> SeededUser:
        return self.a.customers[0]

    @property
    def a2(self) -> SeededUser:
        return self.a.customers[1]

    @property
    def b1(self) -> SeededUser:
        return self.b.customers[0]


def set_tenant(conn: psycopg.Connection, tenant_id: UUID | str) -> None:
    """Set the tenant for the current transaction, as the app does."""
    conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tenant_id),))


def insert_two_tenants(conn: psycopg.Connection) -> TwoTenants:
    """Empty the four tables, then insert both tenants in one transaction."""
    now = datetime.now(UTC)
    # Pipeline mode sends the ~40 inserts without waiting for each reply: seconds faster on Neon.
    with conn.pipeline(), conn.transaction():
        # TRUNCATE ignores RLS, so it also clears rows left by an interrupted run.
        conn.execute("TRUNCATE tenants, users, orders, order_items")
        a = _insert_tenant(conn, "tenant-a", (SHARED_EMAIL, "a2@customer.example"), now, 10)
        b = _insert_tenant(conn, "tenant-b", (SHARED_EMAIL,), now, 11)
    return TwoTenants(a=a, b=b, now=now)


def _insert_tenant(
    conn: psycopg.Connection,
    slug: str,
    emails: tuple[str, ...],
    now: datetime,
    minutes_old: int,
) -> SeededTenant:
    # minutes_old differs per tenant, so a created_at value identifies whose row it came from.
    tenant_id, created_at = uuid4(), now - timedelta(minutes=minutes_old)
    conn.execute(
        "INSERT INTO tenants (id, name, slug) VALUES (%s, %s, %s)", (tenant_id, slug.title(), slug)
    )
    # FORCE applies RLS to the owner too, so even the fixture needs the tenant set. Neon's owner
    # has BYPASSRLS and would hide a missing call; CI's owner doesn't.
    set_tenant(conn, tenant_id)
    customers = tuple(_insert_user(conn, tenant_id, email, now, created_at) for email in emails)
    expired = _insert_user(
        conn, tenant_id, f"demo@{slug}.example", now, created_at, expired_demo=True
    )
    return SeededTenant(id=tenant_id, slug=slug, customers=customers, expired_demo=expired)


def _insert_user(
    conn: psycopg.Connection,
    tenant_id: UUID,
    email: str,
    now: datetime,
    created_at: datetime,
    *,
    expired_demo: bool = False,
) -> SeededUser:
    user_id = uuid4()
    conn.execute(
        "INSERT INTO users (id, tenant_id, email, role, is_demo, expires_at, ip_hash, created_at)"
        " VALUES (%s, %s, %s, 'customer', %s, %s, %s, %s)",
        (
            user_id,
            tenant_id,
            email,
            expired_demo,
            now - timedelta(hours=1) if expired_demo else None,
            SHARED_IP_HASH if expired_demo else None,
            created_at,
        ),
    )
    orders = []
    for number, days_ago in (("VO-10001", 20), ("VO-10002", 5)):
        order = SeededOrder(id=uuid4(), item_id=uuid4())
        insert_order(
            conn,
            order_id=order.id,
            tenant_id=tenant_id,
            customer_id=user_id,
            number=number,
            placed_at=now - timedelta(days=days_ago),
        )
        insert_item(conn, item_id=order.item_id, tenant_id=tenant_id, order_id=order.id)
        orders.append(order)
    return SeededUser(id=user_id, email=email, created_at=created_at, orders=tuple(orders))


def insert_order(
    conn: psycopg.Connection,
    *,
    order_id: UUID,
    tenant_id: UUID,
    customer_id: UUID,
    number: str,
    placed_at: datetime,
) -> None:
    """Insert one order; the IDs are separate so a test can mix tenants on purpose."""
    conn.execute(
        "INSERT INTO orders (id, tenant_id, customer_id, order_number, status, placed_at,"
        " total_cents, currency) VALUES (%s, %s, %s, %s, 'shipped', %s, 5000, 'USD')",
        (order_id, tenant_id, customer_id, number, placed_at),
    )


def insert_item(
    conn: psycopg.Connection, *, item_id: UUID, tenant_id: UUID, order_id: UUID
) -> None:
    """Insert one order item; the IDs are separate so a test can mix tenants on purpose."""
    conn.execute(
        "INSERT INTO order_items (id, tenant_id, order_id, sku, name, size, qty, price_cents)"
        " VALUES (%s, %s, %s, 'SKU-1', 'Canvas sneaker', '42', 1, 5000)",
        (item_id, tenant_id, order_id),
    )


def snapshot(conn: psycopg.Connection, tenant_id: UUID) -> dict[UUID, str]:
    """Every RLS-table row of one tenant as {id: full row text}, to detect any change to it."""
    rows: dict[UUID, str] = {}
    with conn.transaction():
        set_tenant(conn, tenant_id)
        for table in TENANT_TABLES:
            query = sql.SQL("SELECT id, t::text FROM {} AS t WHERE tenant_id = %s")
            rows.update(conn.execute(query.format(sql.Identifier(table)), (tenant_id,)).fetchall())
    return rows


def empty_database(conn: psycopg.Connection) -> None:
    """Remove every row; TRUNCATE ignores RLS, so this needs no tenant."""
    conn.execute("TRUNCATE tenants, users, orders, order_items")


def count_rows(conn: psycopg.Connection) -> dict[str, int]:
    """Rows per table over all tenants. Set per tenant, because RLS applies to the owner too."""
    counts = dict.fromkeys(("tenants", *TENANT_TABLES), 0)
    with conn.transaction():
        tenant_ids = [row[0] for row in conn.execute("SELECT id FROM tenants").fetchall()]
        counts["tenants"] = len(tenant_ids)
        for tenant_id in tenant_ids:
            set_tenant(conn, tenant_id)
            for table in TENANT_TABLES:
                query = sql.SQL("SELECT count(*) FROM {} WHERE tenant_id = %s")
                row = conn.execute(query.format(sql.Identifier(table)), (tenant_id,)).fetchone()
                counts[table] += row[0] if row else 0
    return counts
