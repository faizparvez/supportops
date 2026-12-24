"""The seed command: repeatable, harmless to demo customers, and strict about its settings
(AC18, AC34, R11, R23, R25).
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.settings import make_settings
from support.tenants import count_rows, empty_database, snapshot
from supportops.auth.passwords import verify_password
from supportops.db.engine import build_engine
from supportops.db.models import Order
from supportops.db.repositories.orders import copy_orders, list_orders
from supportops.db.repositories.tenants import get_tenant_by_slug
from supportops.db.repositories.users import create_demo_customer, get_user_by_email
from supportops.db.session import tenant_session, transaction
from supportops.demo.constants import (
    DEMO_ADMIN_EMAIL,
    SAMPLE_CUSTOMER_EMAIL,
    SEEDED_AT,
    STARTER_QUESTIONS,
    SUPPORT_CONTACT,
)
from supportops.seed.__main__ import main
from supportops.seed.data import PLANLOOM, VELOURA
from supportops.seed.seeder import seed

pytestmark = pytest.mark.integration

PASSWORD = "seeded-admin-password-123"  # noqa: S105
NEW_PASSWORD = "rotated-admin-password-456"  # noqa: S105


# AC18, R25
async def test_seeding_twice_refreshes_dates_without_duplicates(
    database_url: SecretStr, owner_conn: psycopg.Connection
) -> None:
    empty_database(owner_conn)
    first, second = datetime.now(UTC) - timedelta(days=3), datetime.now(UTC)
    sample_id = VELOURA.user_id(VELOURA.users[0])
    engine = build_engine(database_url.get_secret_value())
    try:
        await seed(engine, admin_password=PASSWORD, now=first)
        after_first = count_rows(owner_conn)
        async with tenant_session(engine, VELOURA.id) as session:
            demo = await create_demo_customer(
                session,
                VELOURA.id,
                ip_hash="a" * 64,
                now=first,
                expires_at=first + timedelta(hours=24),
            )
            copied = await copy_orders(
                session,
                VELOURA.id,
                source_customer_id=sample_id,
                customer_id=demo.id,
                shift=timedelta(0),
            )
        demo_before = {o.id for o in await orders_of(engine, demo.id)}

        await seed(engine, admin_password=NEW_PASSWORD, now=second)

        async with transaction(engine) as session:
            veloura = await get_tenant_by_slug(session, VELOURA.slug)
        async with tenant_session(engine, VELOURA.id) as session:
            admin = await get_user_by_email(session, VELOURA.id, "admin@veloura.example")
            demo_admin = await get_user_by_email(session, VELOURA.id, DEMO_ADMIN_EMAIL)
            sample = await get_user_by_email(session, VELOURA.id, SAMPLE_CUSTOMER_EMAIL)
        sample_orders = await orders_of(engine, sample_id)
        demo_after = {o.id for o in await orders_of(engine, demo.id)}
    finally:
        await engine.dispose()

    assert after_first["tenants"] == 2
    assert 25 <= len(sample_orders) <= 35
    after_second = count_rows(owner_conn)
    assert after_second["tenants"] == 2
    assert after_second["users"] == after_first["users"] + 1, "only the demo customer is new"
    assert after_second["orders"] == after_first["orders"] + copied
    # Spec 03, R34: the seed documents and their queued jobs are not duplicated.
    assert after_first["documents"] == after_second["documents"] == 6
    assert after_first["jobs"] == after_second["jobs"] == 6
    assert demo_before and demo_after == demo_before, "the demo customer kept their own copies"

    assert {(o.order_number, o.placed_at) for o in sample_orders} == {
        (o.order_number, o.placed_at) for o in VELOURA.users[0].orders(second)
    }
    assert veloura is not None
    assert datetime.fromisoformat(veloura.settings[SEEDED_AT]) == second

    assert admin is not None and admin.can_upload and admin.role == "admin"
    assert await verify_password(NEW_PASSWORD, admin.password_hash), "reseeding can rotate it"
    assert demo_admin is not None and demo_admin.is_demo
    assert (demo_admin.can_upload, demo_admin.password_hash) == (False, None)
    assert demo_admin.expires_at is None, "cleanup must never delete it"
    assert sample is not None and sample.password_hash is None


async def orders_of(engine: AsyncEngine, customer_id: UUID) -> list[Order]:
    async with tenant_session(engine, VELOURA.id) as session:
        return await list_orders(session, VELOURA.id, customer_id)


# AC34 (a sync test: main() starts its own event loop)
@pytest.mark.parametrize("password", [None, "nineteen-chars-long"])
def test_a_missing_or_short_password_writes_nothing(
    password: str | None,
    database_url: SecretStr,
    owner_conn: psycopg.Connection,
    capsys: pytest.CaptureFixture[str],
) -> None:
    empty_database(owner_conn)

    code = main(make_settings(database_url=database_url, seed_admin_password=password))

    assert code == 1
    error = capsys.readouterr().err
    assert "SEED_ADMIN_PASSWORD" in error and "20" in error
    assert password is None or password not in error
    assert set(count_rows(owner_conn).values()) == {0}


def test_a_missing_owner_url_is_explained(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(make_settings(database_url=None, seed_admin_password=PASSWORD)) == 1
    assert "DATABASE_URL" in capsys.readouterr().err


# R23, R25
def test_the_command_seeds_both_tenants(
    database_url: SecretStr, owner_conn: psycopg.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    empty_database(owner_conn)

    assert main(make_settings(database_url=database_url, seed_admin_password=PASSWORD)) == 0

    assert PASSWORD not in "".join(capsys.readouterr())
    assert snapshot(owner_conn, VELOURA.id)
    assert snapshot(owner_conn, PLANLOOM.id)


# Spec 04, AC36 (R44: the chat reads both from tenants.settings; reseeding writes the same values)
async def test_settings_hold_starter_questions_and_contact_after_reseed(
    database_url: SecretStr, owner_conn: psycopg.Connection
) -> None:
    empty_database(owner_conn)
    engine = build_engine(database_url.get_secret_value())
    try:
        seen = []
        for _ in range(2):
            await seed(engine, admin_password=PASSWORD, now=datetime.now(UTC))
            async with transaction(engine) as session:
                for tenant in (VELOURA, PLANLOOM):
                    row = await get_tenant_by_slug(session, tenant.slug)
                    assert row is not None
                    assert row.settings[STARTER_QUESTIONS] == list(tenant.starter_questions)
                    assert row.settings[SUPPORT_CONTACT] == tenant.support_contact
                    seen.append((row.settings[STARTER_QUESTIONS], row.settings[SUPPORT_CONTACT]))
    finally:
        await engine.dispose()

    assert seen[:2] == seen[2:]
