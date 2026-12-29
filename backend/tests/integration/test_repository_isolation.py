"""Every repository function, aimed at another tenant (AC7 with RLS, AC8 without it).

Each probe calls one function with tenant B's IDs, or with a value both tenants share (email,
IP hash, document title and hash, a claimable job), and returns the IDs it could reach.
Changes to tenant B's rows are found by comparing a full snapshot from before and after.

To cover a new function, add a probe to PROBES. The coverage test fails until you do.
"""

import importlib
import inspect
import pkgutil
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from support.leaks import LeakCounter
from support.tenants import (
    CHUNK_TEXT,
    FIXTURE_MODEL,
    SHARED_CONTENT,
    SHARED_EMAIL,
    SHARED_IP_HASH,
    SHARED_LLM_MODEL,
    SHARED_MESSAGE,
    SHARED_TITLE,
    JobBait,
    TwoTenants,
    snapshot,
)
from supportops.db import repositories
from supportops.db.repositories import tenants, users
from supportops.db.session import tenant_session, transaction

pytestmark = pytest.mark.integration

Probe = Callable[[AsyncSession, TwoTenants, UUID], Awaitable[set[UUID]]]

# These find the tenant itself, before any is set, so they have no tenant filter by design (R7).
TENANT_LOOKUPS = {"tenants.get_tenant_by_slug", "tenants.get_tenant", "tenants.list_tenant_ids"}


# Inserts aimed at tenant B are refused by the WITH CHECK policy: an error, not an empty result.
INSERTS = {
    "users.create_demo_customer",
    "documents.create_document",
    "jobs.enqueue_job",
    "chunks.replace_chunks",
    "conversations.create_conversation",
    "messages.add_message",
    "llm_calls.record_llm_call",
    "tickets.create_or_get_ticket",
    "tool_calls.record_tool_call",
    "refunds.insert_if_no_open",
    "approvals.insert_approval",
}
# The fixture's vector, as the list a caller passes to hybrid_search.
FIXTURE_QUERY_VECTOR = [1.0] + [0.0] * 383


def repository(name: str) -> Any:
    """Imported on use, so a problem in one module can't stop the other modules' probes."""
    return importlib.import_module(f"supportops.db.repositories.{name}")


def orders_module() -> Any:
    return repository("orders")


def bait_of(world: TwoTenants) -> JobBait:
    """Tenant B's claimable rows; every probe below runs on the bait fixture."""
    assert world.b.bait is not None, "use the two_tenants_with_job_bait fixture"
    return world.b.bait


async def probe_get_user(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    user = await users.get_user(session, tenant_id, world.b1.id)
    return {user.id} if user else set()


async def probe_get_user_by_email(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    user = await users.get_user_by_email(session, tenant_id, SHARED_EMAIL)
    return {user.id} if user else set()


async def probe_create_demo_customer(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    user = await users.create_demo_customer(
        session,
        tenant_id,
        ip_hash=SHARED_IP_HASH,
        now=world.now,
        expires_at=world.now + timedelta(hours=24),
    )
    return {user.id}


async def probe_recent_demo_signups(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    times = await users.recent_demo_signups(
        session,
        tenant_id,
        ip_hash=SHARED_IP_HASH,
        since=world.now - timedelta(hours=1),
        limit=10,
    )
    by_time = {t.expired_demo.created_at: t.expired_demo.id for t in (world.a, world.b)}
    return {by_time[time] for time in times}


async def probe_delete_expired_demo_users(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    await users.delete_expired_demo_users(session, tenant_id, now=world.now)
    return set()  # deletions show up in the snapshot


async def probe_expired_demo_conversation_ids(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    return set(await users.expired_demo_conversation_ids(session, tenant_id, now=world.now))


async def probe_list_orders(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    orders = await orders_module().list_orders(session, tenant_id, world.b1.id)
    return {row.id for order in orders for row in (order, *order.items)}


async def probe_get_order_by_number(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Both tenants (and both customers) have VO-10001: only the filters pick one row.
    order = await orders_module().get_order_by_number(session, tenant_id, world.b1.id, "VO-10001")
    return {order.id} if order else set()


async def probe_copy_orders(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    copied = await orders_module().copy_orders(
        session,
        tenant_id,
        source_customer_id=world.b1.id,
        customer_id=world.a1.id,
        shift=timedelta(0),
    )
    # Copies get new IDs, so a leak shows as a count: report the source orders as reached.
    return {order.id for order in world.b1.orders} if copied else set()


# ---------- Ingestion (spec 03, R43) ----------


async def probe_create_document(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    await repository("documents").create_document(
        session,
        tenant_id,
        title=SHARED_TITLE,
        filename="refunds.md",
        source_type="md",
        content=SHARED_CONTENT,
        uploaded_by=None,
    )
    return set()  # a new row with a new ID; any change to tenant B shows up in the snapshot


async def probe_get_document(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    document = await repository("documents").get_document(
        session, tenant_id, world.b.indexed_document.id
    )
    return {document.id} if document else set()


async def probe_list_documents(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    return {row.id for row in await repository("documents").list_documents(session, tenant_id)}


async def probe_requeue_document(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    await repository("documents").requeue_document(
        session, tenant_id, world.b.indexed_document.id, content=b"# changed\n"
    )
    return set()  # changes show up in the snapshot


async def probe_set_document_status(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    await repository("documents").set_document_status(
        session,
        tenant_id,
        bait_of(world).queued.id,
        "failed",
        error="Document too large",
        clear_content=True,
    )
    return set()


async def probe_enqueue_job(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    # Aimed at tenant B's document. With tenant A's ID the composite foreign key refuses it
    # (a savepoint keeps the transaction usable); with tenant B's ID, RLS refuses the insert.
    try:
        async with session.begin_nested():
            job = await repository("jobs").enqueue_job(
                session, tenant_id, world.b.indexed_document.id, max_attempts=3
            )
    except IntegrityError:
        return set()
    return {job.document_id}


async def probe_has_active_job(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    document_id = bait_of(world).queued.id
    active = await repository("jobs").has_active_job(session, tenant_id, document_id)
    return {document_id} if active else set()


async def probe_claim_next_job(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    job = await repository("jobs").claim_next_job(
        session, tenant_id, worker_id="probe-worker", lease_seconds=300
    )
    return {job.id} if job else set()


async def probe_find_expired_job(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    job = await repository("jobs").find_expired_job(session, tenant_id)
    return {job.id} if job else set()


async def probe_expire_job(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    job_id = bait_of(world).expired.job_id
    expired = await repository("jobs").expire_job(
        session, tenant_id, job_id, requeue_after_seconds=0, last_error="probe"
    )
    return {job_id} if expired else set()


async def probe_fence_job(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    # The bait's locked_by matches, so only the tenant filter can stop this update.
    job_id = bait_of(world).expired.job_id
    fenced = await repository("jobs").fence_job(
        session, tenant_id, job_id, worker_id="dead-worker", status="done"
    )
    return {job_id} if fenced else set()


async def probe_replace_chunks(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    chunks = repository("chunks")
    new = chunks.NewChunk(
        ordinal=0,
        text="probe",
        embedding=[1.0] + [0.0] * 383,
        embedding_model=FIXTURE_MODEL,
        metadata={},
    )
    try:
        async with session.begin_nested():
            await chunks.replace_chunks(session, tenant_id, world.b.indexed_document.id, [new])
    except IntegrityError:
        return set()  # the foreign key refused a tenant A chunk on tenant B's document
    return set()  # B's deleted or added chunks show up in the snapshot


async def probe_other_model_exists(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Only tenant B has a chunk from another model (the bait), so True means B was reached.
    found = await repository("chunks").other_model_exists(session, tenant_id, FIXTURE_MODEL)
    return set(bait_of(world).expired.chunk_ids) if found else set()


# ---------- Conversations, messages, LLM calls, search (spec 04, R55) ----------


async def probe_count_conversations(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    count = await repository("conversations").count_conversations(
        session, tenant_id, customer_id=world.b1.id
    )
    return {world.b.conversation.id} if count else set()


async def probe_create_conversation(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # For tenant B's customer: the composite foreign key refuses it under tenant A's ID, and
    # RLS refuses it under tenant B's.
    try:
        async with session.begin_nested():
            await repository("conversations").create_conversation(
                session, tenant_id, customer_id=world.b1.id
            )
    except IntegrityError:
        return set()
    return set()  # a new row with a new ID; any change to tenant B shows up in the snapshot


async def probe_get_conversation(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    conversation = await repository("conversations").get_conversation(
        session, tenant_id, world.b.conversation.id
    )
    return {conversation.id} if conversation else set()


async def probe_touch_conversation(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    await repository("conversations").touch_conversation(
        session, tenant_id, world.b.conversation.id
    )
    return set()  # a changed updated_at shows up in the snapshot


async def probe_set_intent(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    await repository("conversations").set_intent(
        session, tenant_id, world.b.conversation.id, "complaint"
    )
    return set()  # a changed intent_last shows up in the snapshot


async def probe_set_status(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    await repository("conversations").set_status(
        session, tenant_id, world.b.conversation.id, "escalated"
    )
    return set()  # a changed status shows up in the snapshot


async def probe_list_conversations(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    rows = await repository("conversations").list_conversations(
        session, tenant_id, customer_id=world.b1.id
    )
    return {row.id for row in rows}


async def probe_list_messages(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    rows = await repository("messages").list_messages(session, tenant_id, world.b.conversation.id)
    return {row.id for row in rows}


async def probe_add_message(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    try:
        async with session.begin_nested():
            await repository("messages").add_message(
                session, tenant_id, world.b.conversation.id, role="user", content=SHARED_MESSAGE
            )
    except IntegrityError:
        return set()  # the foreign key refused a tenant A message in tenant B's conversation
    return set()


async def probe_recent_messages(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    rows = await repository("messages").recent_messages(
        session, tenant_id, world.b.conversation.id, limit=10
    )
    return {row.id for row in rows}


async def probe_record_llm_call(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    try:
        async with session.begin_nested():
            await repository("llm_calls").record_llm_call(
                session,
                tenant_id,
                conversation_id=world.b.conversation.id,
                role="answer",
                provider="groq",
                model=SHARED_LLM_MODEL,
                prompt_tokens=1200,
                completion_tokens=80,
                usage_reported=True,
                latency_ms=900,
                fallback_used=False,
                status="ok",
            )
    except IntegrityError:
        return set()
    return set()


async def probe_create_or_get_ticket(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Tenant B's conversation and customer already have a ticket in this very category, so a
    # lookup that forgot its tenant would hand back tenant B's ticket instead of an error.
    try:
        async with session.begin_nested():
            ticket, _ = await repository("tickets").create_or_get_ticket(
                session,
                tenant_id,
                conversation_id=world.b.conversation.id,
                customer_id=world.b1.id,
                category="complaint",
                summary=SHARED_MESSAGE,
                transcript=SHARED_MESSAGE,
            )
    except IntegrityError:
        return set()  # the foreign keys refused tenant B's conversation and customer
    return {ticket.id}


async def probe_record_tool_call(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    try:
        async with session.begin_nested():
            await repository("tool_calls").record_tool_call(
                session,
                tenant_id,
                conversation_id=world.b.conversation.id,
                tool_name="lookup_order",
                args={"order_number": "VO-10001"},
                result_summary="found VO-10001",
                status="ok",
                latency_ms=12,
            )
    except IntegrityError:
        return set()
    return set()


async def probe_list_tool_calls(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    rows = await repository("tool_calls").list_for_conversation(
        session, tenant_id, world.b.conversation.id
    )
    return {row.id for row in rows}


async def probe_list_recent_tool_calls(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Both forms: the whole tenant, and narrowed to tenant B's own customer.
    module = repository("tool_calls")
    rows = await module.list_recent(session, tenant_id)
    rows += await module.list_recent(session, tenant_id, customer_id=world.b1.id)
    return {row.id for row in rows}


async def probe_insert_refund_if_no_open(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Tenant B's first order already has an open refund, so a conflict check that forgot its
    # tenant would silently do nothing instead of failing on tenant B's order.
    try:
        async with session.begin_nested():
            refund_id = await repository("refunds").insert_if_no_open(
                session,
                tenant_id,
                conversation_id=world.b.conversation.id,
                order_id=world.b1.orders[0].id,
                customer_id=world.b1.id,
                amount_cents=5000,
                currency="USD",
                reason="Wrong size",
            )
    except IntegrityError:
        return set()  # the foreign keys refused tenant B's order, conversation and customer
    return {refund_id} if refund_id else set()


async def probe_open_refunds_for_order(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    rows = await repository("refunds").open_refunds_for_order(
        session, tenant_id, world.b1.orders[0].id
    )
    return {row.id for row in rows}


async def probe_find_unfinished_for_order(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    row = await repository("refunds").find_unfinished_for_order(
        session, tenant_id, world.b.conversation.id, world.b1.orders[0].id
    )
    return {row.id} if row else set()


async def probe_get_refund(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    row = await repository("refunds").get_refund(session, tenant_id, world.b.conversation.refund_id)
    return {row.id} if row else set()


async def probe_insert_approval(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Tenant B's refund already has an approval: a lookup without its tenant would return it.
    try:
        async with session.begin_nested():
            approval = await repository("approvals").insert_approval(
                session,
                tenant_id,
                conversation_id=world.b.conversation.id,
                refund_id=world.b.conversation.refund_id,
                policy_result={"eligible": True},
                prior_status="active",
            )
    except (IntegrityError, RuntimeError):
        return set()  # refused by a key, or the conflicting row is not visible to this tenant
    return {approval.id}


async def probe_get_approval_for_refund(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    row = await repository("approvals").get_for_refund(
        session, tenant_id, world.b.conversation.refund_id
    )
    return {row.id} if row else set()


async def probe_load_approval_with_refund(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    pair = await repository("approvals").load_with_refund(
        session, tenant_id, world.b.conversation.approval_id
    )
    return {pair[0].id, pair[1].id} if pair else set()


async def probe_list_open_approvals(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    pairs = await repository("approvals").list_open(session, tenant_id)
    return {row.id for pair in pairs for row in pair}


async def probe_decide(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    decided = await repository("approvals").decide(
        session,
        tenant_id,
        world.b.conversation.approval_id,
        status="approved",
        decided_by=world.b1.id,
        reason="because",
        now=world.now,
    )
    return {world.b.conversation.approval_id} if decided else set()


async def probe_complete_approval(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    row = await repository("approvals").complete(
        session,
        tenant_id,
        world.b.conversation.approval_id,
        outcome_message_id=world.b.conversation.message_id,
    )
    return {row.id} if row else set()


async def probe_lock_status(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    status = await repository("conversations").lock_status(
        session, tenant_id, world.b.conversation.id
    )
    return {world.b.conversation.id} if status else set()


async def probe_get_order(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    order = await orders_module().get_order(session, tenant_id, world.b1.id, world.b1.orders[0].id)
    return {order.id} if order else set()


async def probe_get_message(session: AsyncSession, world: TwoTenants, tenant_id: UUID) -> set[UUID]:
    message = await repository("messages").get_message(
        session, tenant_id, world.b.conversation.id, world.b.conversation.message_id
    )
    return {message.id} if message else set()


async def probe_hybrid_search(
    session: AsyncSession, world: TwoTenants, tenant_id: UUID
) -> set[UUID]:
    # Both tenants' chunks have the same text and vector, so only the tenant filter separates them.
    hits = await repository("search").hybrid_search(
        session,
        tenant_id,
        CHUNK_TEXT,
        FIXTURE_QUERY_VECTOR,
        5,
        rrf_k=60,
        ef_search=100,
        model_id=FIXTURE_MODEL,
    )
    return {hit.chunk_id for hit in hits}


PROBES: dict[str, Probe] = {
    "users.get_user": probe_get_user,
    "users.get_user_by_email": probe_get_user_by_email,
    "users.create_demo_customer": probe_create_demo_customer,
    "users.recent_demo_signups": probe_recent_demo_signups,
    "users.delete_expired_demo_users": probe_delete_expired_demo_users,
    "users.expired_demo_conversation_ids": probe_expired_demo_conversation_ids,
    "orders.list_orders": probe_list_orders,
    "orders.get_order_by_number": probe_get_order_by_number,
    "orders.get_order": probe_get_order,
    "messages.get_message": probe_get_message,
    "orders.copy_orders": probe_copy_orders,
    "documents.create_document": probe_create_document,
    "documents.get_document": probe_get_document,
    "documents.list_documents": probe_list_documents,
    "documents.requeue_document": probe_requeue_document,
    "documents.set_document_status": probe_set_document_status,
    "jobs.enqueue_job": probe_enqueue_job,
    "jobs.has_active_job": probe_has_active_job,
    "jobs.claim_next_job": probe_claim_next_job,
    "jobs.find_expired_job": probe_find_expired_job,
    "jobs.expire_job": probe_expire_job,
    "jobs.fence_job": probe_fence_job,
    "chunks.replace_chunks": probe_replace_chunks,
    "chunks.other_model_exists": probe_other_model_exists,
    "conversations.count_conversations": probe_count_conversations,
    "conversations.create_conversation": probe_create_conversation,
    "conversations.get_conversation": probe_get_conversation,
    "conversations.touch_conversation": probe_touch_conversation,
    "conversations.list_conversations": probe_list_conversations,
    "messages.list_messages": probe_list_messages,
    "conversations.set_intent": probe_set_intent,
    "conversations.set_status": probe_set_status,
    "messages.add_message": probe_add_message,
    "messages.recent_messages": probe_recent_messages,
    "llm_calls.record_llm_call": probe_record_llm_call,
    "tickets.create_or_get_ticket": probe_create_or_get_ticket,
    "tool_calls.record_tool_call": probe_record_tool_call,
    "tool_calls.list_for_conversation": probe_list_tool_calls,
    "tool_calls.list_recent": probe_list_recent_tool_calls,
    "refunds.insert_if_no_open": probe_insert_refund_if_no_open,
    "refunds.open_refunds_for_order": probe_open_refunds_for_order,
    "refunds.find_unfinished_for_order": probe_find_unfinished_for_order,
    "refunds.get_refund": probe_get_refund,
    "approvals.insert_approval": probe_insert_approval,
    "approvals.get_for_refund": probe_get_approval_for_refund,
    "approvals.load_with_refund": probe_load_approval_with_refund,
    "approvals.list_open": probe_list_open_approvals,
    "approvals.decide": probe_decide,
    "approvals.complete": probe_complete_approval,
    "conversations.lock_status": probe_lock_status,
    "search.hybrid_search": probe_hybrid_search,
}
each_probe = pytest.mark.parametrize("name", sorted(PROBES))


def repository_functions() -> dict[str, Callable[..., Any]]:
    """Public functions defined in any module of db/repositories, found by inspection."""
    found: dict[str, Callable[..., Any]] = {}
    for info in pkgutil.iter_modules(repositories.__path__):
        module = importlib.import_module(f"{repositories.__name__}.{info.name}")
        for name, function in inspect.getmembers(module, inspect.isfunction):
            if function.__module__ == module.__name__ and not name.startswith("_"):
                found[f"{info.name}.{name}"] = function
    return found


# AC7
def test_every_repository_function_has_a_probe() -> None:
    assert set(repository_functions()) == set(PROBES) | TENANT_LOOKUPS


# R13
def test_signatures_take_the_tenant_and_order_functions_the_customer() -> None:
    functions = {k: f for k, f in repository_functions().items() if k not in TENANT_LOOKUPS}
    modules = ("users", "orders", "documents", "jobs", "chunks")
    for module in (
        *modules,
        "conversations",
        "messages",
        "llm_calls",
        "tickets",
        "tool_calls",
        "refunds",
        "approvals",
        "search",
    ):
        assert any(name.startswith(f"{module}.") for name in functions), module

    for name, function in functions.items():
        parameters = inspect.signature(function).parameters
        assert list(parameters)[:2] == ["session", "tenant_id"], name
        assert parameters["tenant_id"].default is inspect.Parameter.empty, name
        if name.startswith("orders."):
            assert "customer_id" in parameters, name


async def run_probe(
    name: str,
    label: str,
    engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    world: TwoTenants,
    tenant_argument: UUID,
    leak_counter: LeakCounter,
) -> tuple[set[UUID], bool]:
    """Run one probe in tenant A's context and record it. Returns (IDs reached, RLS refused)."""
    before = snapshot(owner_conn, world.b.id)
    assert set(before) >= {world.b1.id, world.b.expired_demo.id}
    refused = False
    reached: set[UUID] = set()
    try:
        async with tenant_session(engine, world.a.id) as session:
            reached = await PROBES[name](session, world, tenant_argument)
    except DBAPIError as error:
        if "row-level security" not in str(error.orig):
            raise
        refused = True
    after = snapshot(owner_conn, world.b.id)

    changed = {row for row in before.keys() | after.keys() if before.get(row) != after.get(row)}
    leaked = leak_counter.record(
        f"{name} ({label})", reached | changed, before.keys() | after.keys()
    )
    assert leaked == 0
    return reached, refused


# AC7 (tenant A's own ID with tenant B's customer: what a forged customer ID would look like)
@each_probe
async def test_tenant_b_is_unreachable_with_tenant_a_argument(
    name: str,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants_with_job_bait: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    await run_probe(
        name,
        "app role",
        app_engine,
        owner_conn,
        two_tenants_with_job_bait,
        two_tenants_with_job_bait.a.id,
        leak_counter,
    )


# AC7 (the wrong tenant ID reaches the repository: RLS alone has to stop it)
@each_probe
async def test_tenant_b_is_unreachable_with_tenant_b_argument(
    name: str,
    app_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants_with_job_bait: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    reached, refused = await run_probe(
        name,
        "app role, wrong tenant argument",
        app_engine,
        owner_conn,
        two_tenants_with_job_bait,
        two_tenants_with_job_bait.b.id,
        leak_counter,
    )

    assert reached == set()
    assert refused is (name in INSERTS), "only inserts are an error"


# AC8, CI only (no RLS here, so this proves the explicit filters work on their own)
@each_probe
async def test_filters_alone_protect_tenant_b(
    name: str,
    superuser_engine: AsyncEngine,
    owner_conn: psycopg.Connection,
    two_tenants_with_job_bait: TwoTenants,
    leak_counter: LeakCounter,
) -> None:
    await run_probe(
        name,
        "superuser, filters only",
        superuser_engine,
        owner_conn,
        two_tenants_with_job_bait,
        two_tenants_with_job_bait.a.id,
        leak_counter,
    )


# ---------- The same functions do work for their own tenant ----------


async def test_user_functions_reach_their_own_tenant(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a, now = two_tenants.a, two_tenants.now
    async with tenant_session(app_engine, a.id) as session:
        by_id = await users.get_user(session, a.id, two_tenants.a1.id)
        by_email = await users.get_user_by_email(session, a.id, SHARED_EMAIL)
        assert by_id is not None and by_id is by_email

        async def signups(limit: int) -> list[Any]:
            return await users.recent_demo_signups(
                session,
                a.id,
                ip_hash=SHARED_IP_HASH,
                since=now - timedelta(hours=1),
                limit=limit,
            )

        demo = await users.create_demo_customer(
            session, a.id, ip_hash=SHARED_IP_HASH, now=now, expires_at=now + timedelta(hours=24)
        )
        assert (demo.role, demo.is_demo, demo.can_upload) == ("customer", True, False)
        assert demo.password_hash is None
        assert demo.email == f"demo-{demo.id}@veloura.example"
        assert await signups(10) == [now, a.expired_demo.created_at], "newest first"
        assert await signups(1) == [now]

        assert await users.delete_expired_demo_users(session, a.id, now=now) == 1
        assert await users.get_user(session, a.id, a.expired_demo.id) is None
        assert await users.get_user(session, a.id, demo.id) is not None


# R9 (a replayed node finds its ticket: same conversation and category, one row)
async def test_create_or_get_ticket_is_idempotent(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    async with tenant_session(app_engine, a.id) as session:
        tickets_module = repository("tickets")

        async def file(category: str) -> tuple[Any, bool]:
            return await tickets_module.create_or_get_ticket(
                session,
                a.id,
                conversation_id=a.conversation.id,
                customer_id=two_tenants.a1.id,
                category=category,
                summary="first",
                transcript="user: first",
            )

        first, created_first = await file("human_request")
        again, created_again = await file("human_request")
        other, created_other = await file("refund_request")

        assert (created_first, created_again, created_other) == (True, False, True)
        assert first.id == again.id and other.id != first.id
        assert (first.status, first.summary) == ("open", "first")
        count = (
            await session.execute(
                text("SELECT count(*) FROM tickets WHERE category = 'human_request'")
            )
        ).scalar_one()
        assert count == 1
        # The fixture's own complaint ticket was found, not duplicated.
        _, created_complaint = await file("complaint")
        assert created_complaint is False


async def test_tool_calls_of_a_conversation_are_listed_after_the_older_ones(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    async with tenant_session(app_engine, a.id) as session:
        module = repository("tool_calls")
        ids = [
            await module.record_tool_call(
                session,
                a.id,
                conversation_id=a.conversation.id,
                tool_name=name,
                args={},
                result_summary=name,
                status="ok",
                latency_ms=1,
            )
            for name in ("list_orders", "create_ticket")
        ]
        rows = await module.list_for_conversation(session, a.id, a.conversation.id)

    # Rows written in one transaction share now(), so only the older fixture row has a fixed place.
    assert rows[0].id == a.conversation.tool_call_id
    assert {row.id for row in rows[1:]} == set(ids)


async def test_tenant_lookups_need_no_context(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a, b = two_tenants.a, two_tenants.b
    async with transaction(app_engine) as session:
        by_slug = await tenants.get_tenant_by_slug(session, a.slug)
        assert by_slug is not None and by_slug.id == a.id
        assert await tenants.get_tenant_by_slug(session, "unknown") is None
        by_id = await tenants.get_tenant(session, b.id)
        assert by_id is not None and by_id.slug == b.slug
        assert set(await tenants.list_tenant_ids(session)) == {a.id, b.id}
