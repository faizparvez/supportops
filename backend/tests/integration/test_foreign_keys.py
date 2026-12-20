"""Composite foreign keys stop cross-tenant links, which RLS can't: FK checks bypass it (AC6)."""

from uuid import uuid4

import psycopg
import pytest
from psycopg import errors

from support.tenants import TwoTenants, insert_item, insert_order, set_tenant

pytestmark = pytest.mark.integration


# AC6 (the row itself is a valid tenant A row, so only the foreign key can refuse it)
def test_order_for_another_tenants_customer_is_refused(
    owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, two_tenants.a.id)
        insert_order(
            owner_conn,
            order_id=uuid4(),
            tenant_id=two_tenants.a.id,
            customer_id=two_tenants.b1.id,
            number="VO-99999",
            placed_at=two_tenants.now,
        )


# AC6
def test_item_for_another_tenants_order_is_refused(
    owner_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with pytest.raises(errors.ForeignKeyViolation), owner_conn.transaction():
        set_tenant(owner_conn, two_tenants.a.id)
        insert_item(
            owner_conn,
            item_id=uuid4(),
            tenant_id=two_tenants.a.id,
            order_id=two_tenants.b1.orders[0].id,
        )


# R5 (the cascade runs even though RLS is forced)
def test_deleting_a_user_deletes_their_orders_and_items(
    app_conn: psycopg.Connection, two_tenants: TwoTenants
) -> None:
    with app_conn.transaction():
        set_tenant(app_conn, two_tenants.a.id)
        app_conn.execute("DELETE FROM users WHERE id = %s", (two_tenants.a1.id,))
        orders = {row[0] for row in app_conn.execute("SELECT id FROM orders")}
        items = {row[0] for row in app_conn.execute("SELECT id FROM order_items")}

    kept = (*two_tenants.a2.orders, *two_tenants.a.expired_demo.orders)
    assert orders == {order.id for order in kept}
    assert items == {order.item_id for order in kept}
