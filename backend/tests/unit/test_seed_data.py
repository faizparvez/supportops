"""The sample data has what the demo and later milestones need (AC18, R23, R24)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import uuid5

import pytest

from support.settings import make_settings
from supportops.ingestion.chunking import SplitSettings, split_document
from supportops.ingestion.filetypes import detect_source_type
from supportops.seed.data import (
    NAMESPACE,
    PLANLOOM,
    VELOURA,
    SampleOrder,
    SampleTenant,
    SeedDocument,
)

NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
STATUSES = {"processing", "shipped", "delivered", "cancelled", "returned"}
REFUND_WINDOW = timedelta(days=30)


def orders_of(tenant: SampleTenant, now: datetime = NOW) -> list[SampleOrder]:
    return [order for user in tenant.users for order in user.orders(now)]


def delivered_within(window: Callable[[timedelta], bool]) -> list[SampleOrder]:
    return [
        order
        for order in orders_of(VELOURA)
        if order.status == "delivered" and order.delivered_at and window(NOW - order.delivered_at)
    ]


# AC18
def test_veloura_has_about_thirty_orders_in_every_status() -> None:
    orders = orders_of(VELOURA)

    assert 25 <= len(orders) <= 35
    assert {order.status for order in orders} == STATUSES
    numbers = [order.order_number for order in orders]
    assert len(set(numbers)) == len(numbers)


# R24 (M5's refund policy needs an order for each outcome)
def test_there_are_delivered_orders_for_every_refund_outcome() -> None:
    inside = delivered_within(lambda age: age <= REFUND_WINDOW)
    outside = delivered_within(lambda age: age > REFUND_WINDOW)

    assert outside
    assert any(not any(item.final_sale for item in order.items) for order in inside), "eligible"
    assert any(any(item.final_sale for item in order.items) for order in inside), "final sale only"


# R27 (the demo script asks where VO-10023 is, then for a refund because the size is wrong)
def test_the_demo_order_is_refundable_and_has_a_size() -> None:
    (order,) = [o for o in orders_of(VELOURA) if o.order_number == "VO-10023"]

    assert order in delivered_within(lambda age: age <= timedelta(days=10))
    assert all(item.size and not item.final_sale for item in order.items)


# AC18 (offsets from the clock passed in, not fixed dates)
@pytest.mark.parametrize("tenant", [VELOURA, PLANLOOM], ids=lambda tenant: tenant.slug)
def test_dates_move_with_the_clock(tenant: SampleTenant) -> None:
    shift = timedelta(days=100, hours=5)
    for before, after in zip(orders_of(tenant, NOW), orders_of(tenant, NOW + shift), strict=True):
        assert after.placed_at == before.placed_at + shift
        if before.delivered_at is None:
            assert after.delivered_at is None
        else:
            assert after.delivered_at == before.delivered_at + shift


@pytest.mark.parametrize("tenant", [VELOURA, PLANLOOM], ids=lambda tenant: tenant.slug)
def test_every_order_is_consistent(tenant: SampleTenant) -> None:
    for order in orders_of(tenant):
        assert order.items, order.order_number
        assert order.total_cents == sum(i.qty * i.price_cents for i in order.items)
        assert order.placed_at < NOW
        assert (order.delivered_at is not None) == (order.status in {"delivered", "returned"})
        if order.delivered_at:
            assert order.placed_at < order.delivered_at < NOW


# R23
def test_veloura_users() -> None:
    users = {user.email: user for user in VELOURA.users}
    customers = [user for user in users.values() if user.role == "customer"]
    admins = [user for user in users.values() if user.role == "admin"]

    assert len(customers) == 1 and customers[0].orders(NOW)
    assert not any(admin.orders(NOW) for admin in admins)
    assert sorted((a.is_demo, a.can_upload, a.has_password) for a in admins) == [
        (False, True, True),  # the upload admin
        (True, False, False),  # the one-click demo admin
    ]


# R23
def test_the_second_tenant_has_its_own_small_set() -> None:
    assert {user.role for user in PLANLOOM.users} == {"admin", "customer"}
    assert 1 <= len(orders_of(PLANLOOM)) <= 5
    assert not any(user.can_upload or user.has_password for user in PLANLOOM.users)


# R23 (.example is reserved, so no address here can belong to a real person)
def test_all_emails_are_fictional_and_lowercase() -> None:
    for tenant in (VELOURA, PLANLOOM):
        for user in tenant.users:
            assert user.email.endswith(".example")
            assert user.email == user.email.lower()


def test_ids_are_fixed_and_unique() -> None:
    ids = [t.id for t in (VELOURA, PLANLOOM)] + [
        tenant.user_id(user) for tenant in (VELOURA, PLANLOOM) for user in tenant.users
    ]

    assert len(set(ids)) == len(ids)
    # Changing this would make the next seed run add a second Veloura instead of updating it.
    assert str(VELOURA.id) == "4b7b03ed-4314-5f95-b879-608128af0a90"


# ---------- Seed documents (spec 03, R32; AC23) ----------

SEED_DOCUMENTS = [(tenant, doc) for tenant in (VELOURA, PLANLOOM) for doc in tenant.documents]


def test_veloura_has_five_documents_and_planloom_one() -> None:
    assert {doc.key for doc in VELOURA.documents} == {
        "returns-and-refunds",
        "shipping",
        "sizing-guide",
        "faq",
        "care-guide",
    }
    assert len(PLANLOOM.documents) == 1


@pytest.mark.parametrize(
    ("tenant", "doc"), SEED_DOCUMENTS, ids=lambda value: getattr(value, "key", "")
)
def test_every_seed_document_ships_inside_the_package(
    tenant: SampleTenant, doc: SeedDocument
) -> None:
    data = tenant.document_bytes(doc)

    assert detect_source_type(doc.filename, data) == "md"
    assert doc.title
    assert len(data) <= 2 * 1024 * 1024, "within the default upload cap"


def test_document_ids_are_fixed_and_distinct() -> None:
    ids = [tenant.document_id(doc) for tenant, doc in SEED_DOCUMENTS]

    assert len(set(ids)) == len(ids)
    assert VELOURA.document_id(VELOURA.documents[0]) == uuid5(
        NAMESPACE, f"veloura/documents/{VELOURA.documents[0].key}"
    )


def test_the_whole_corpus_is_at_most_300_chunks() -> None:
    settings = make_settings()
    limits = SplitSettings(
        chunk_size=settings.chunk_size_chars,
        chunk_overlap=settings.chunk_overlap_chars,
        max_pdf_pages=settings.max_pdf_pages,
        max_chunks=settings.max_chunks_per_document,
    )

    total = sum(
        len(split_document("md", tenant.document_bytes(doc), limits))
        for tenant, doc in SEED_DOCUMENTS
    )

    assert 0 < total <= 300


def test_the_returns_document_states_the_refund_policy() -> None:
    """The same rules as architecture §3.4, which M5's check_refund_policy enforces in code."""
    (returns,) = [doc for doc in VELOURA.documents if doc.key == "returns-and-refunds"]
    text = " ".join(VELOURA.document_bytes(returns).decode().lower().split())

    assert "within 30 days of delivery" in text
    assert "only delivered orders" in text
    assert "final-sale items can't be refunded" in text


# Spec 04, AC36 (R44): every tenant offers a few starter questions and a support contact
@pytest.mark.parametrize("tenant", [VELOURA, PLANLOOM], ids=lambda t: t.slug)
def test_each_tenant_has_starter_questions_and_a_support_contact(tenant: SampleTenant) -> None:
    assert 3 <= len(tenant.starter_questions) <= 5
    assert len(set(tenant.starter_questions)) == len(tenant.starter_questions)
    assert all(question.endswith("?") for question in tenant.starter_questions)
    assert tenant.support_contact.endswith(".example"), "a reserved domain, never a real one"
    assert "@" in tenant.support_contact
