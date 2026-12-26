"""Two tenants with deliberately matching data, inserted with plain SQL as the owner role.

Both tenants share an email address, an IP hash, order numbers, and a document title and
SHA-256. A query that forgets its tenant filter therefore finds the other tenant's row too,
instead of passing by luck.

`insert_two_tenants` adds only rows no worker can claim. `add_job_bait` adds a queued job and an
expired lease per tenant: only isolation tests use it, because a worker's drain would take them.
"""

import hashlib
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from psycopg import sql

TENANT_TABLES = (
    "users",
    "orders",
    "order_items",
    "documents",
    "chunks",
    "jobs",
    "conversations",
    "messages",
    "llm_calls",
    "tickets",
    "tool_calls",
    "refunds",
    "approvals",
)
# TRUNCATE ignores RLS and must name every table that references tenants, plus rate_counters
# (no tenant), so every test starts with empty limits.
ALL_TABLES = (
    "tenants, users, orders, order_items, documents, chunks, jobs,"
    " conversations, messages, llm_calls, tickets, tool_calls, refunds, approvals,"
    " rate_counters"
)
SHARED_EMAIL = "sam@customer.example"
SHARED_IP_HASH = "f" * 64
SHARED_TITLE = "Returns and refunds"
SHARED_CONTENT = b"# Returns and refunds\n\nRefunds are issued within 30 days of delivery.\n"
SHARED_SHA256 = hashlib.sha256(SHARED_CONTENT).hexdigest()
CHUNK_TEXT = "Refunds are issued within 30 days of delivery."
SHARED_MESSAGE = "Can I return my sneakers?"
SHARED_LLM_MODEL = "openai/gpt-oss-120b"
FIXTURE_MODEL = "test/fake-384"
# Only tenant B's bait has a chunk from this model, so a check for "another model in this tenant"
# that forgets its tenant filter finds it.
BAIT_OTHER_MODEL = "test/other-384"
# A fixed unit vector in pgvector's text form: [1,0,0,...] with 384 entries.
FIXTURE_VECTOR = "[" + ",".join(["1"] + ["0"] * 383) + "]"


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
class SeededDocument:
    """One document with its chunks (if indexed) and its job."""

    id: UUID
    job_id: UUID
    chunk_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True)
class SeededConversation:
    """The tenant's first customer's conversation, with a message, LLM call, ticket, tool call,
    and a `requested` refund of their first order with its `pending` approval."""

    id: UUID
    message_id: UUID
    llm_call_id: UUID
    ticket_id: UUID
    tool_call_id: UUID
    refund_id: UUID
    approval_id: UUID


@dataclass(frozen=True)
class JobBait:
    """Rows a worker could claim: one queued job, one processing job whose lease has expired."""

    queued: SeededDocument
    expired: SeededDocument


@dataclass(frozen=True)
class SeededTenant:
    """One tenant: two kinds of customer, regular and expired demo, and an indexed document."""

    id: UUID
    slug: str
    customers: tuple[SeededUser, ...]
    expired_demo: SeededUser
    indexed_document: SeededDocument
    conversation: SeededConversation
    bait: JobBait | None = None

    @property
    def users(self) -> tuple[SeededUser, ...]:
        return (*self.customers, self.expired_demo)

    def ids(self, table: str) -> set[UUID]:
        """Every ID this tenant has in one RLS table."""
        orders = [order for user in self.users for order in user.orders]
        documents = [self.indexed_document]
        if self.bait is not None:
            documents += [self.bait.queued, self.bait.expired]
        return {
            "users": {user.id for user in self.users},
            "orders": {order.id for order in orders},
            "order_items": {order.item_id for order in orders},
            "documents": {document.id for document in documents},
            "chunks": {chunk for document in documents for chunk in document.chunk_ids},
            "jobs": {document.job_id for document in documents},
            "conversations": {self.conversation.id},
            "messages": {self.conversation.message_id},
            "llm_calls": {self.conversation.llm_call_id},
            "tickets": {self.conversation.ticket_id},
            "tool_calls": {self.conversation.tool_call_id},
            "refunds": {self.conversation.refund_id},
            "approvals": {self.conversation.approval_id},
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
    """Empty every table, then insert both tenants in one transaction."""
    now = datetime.now(UTC)
    # Pipeline mode sends the ~40 inserts without waiting for each reply: seconds faster on Neon.
    with conn.pipeline(), conn.transaction():
        # TRUNCATE ignores RLS, so it also clears rows left by an interrupted run.
        conn.execute(f"TRUNCATE {ALL_TABLES}")
        a = _insert_tenant(conn, "tenant-a", (SHARED_EMAIL, "a2@customer.example"), now, 10)
        b = _insert_tenant(conn, "tenant-b", (SHARED_EMAIL,), now, 11)
    return TwoTenants(a=a, b=b, now=now)


def add_job_bait(conn: psycopg.Connection, world: TwoTenants) -> TwoTenants:
    """Give each tenant a claimable queued job and an expired lease (same title and hash).

    A claim or lease-expiry query that forgets its tenant filter would then return tenant B's
    job. Worker tests must not use this: their drain would claim the bait.
    """
    with conn.pipeline(), conn.transaction():
        a = replace(world.a, bait=_insert_bait(conn, world.a.id, world.now, other_model=False))
        b = replace(world.b, bait=_insert_bait(conn, world.b.id, world.now, other_model=True))
    return replace(world, a=a, b=b)


def _insert_bait(
    conn: psycopg.Connection, tenant_id: UUID, now: datetime, *, other_model: bool
) -> JobBait:
    set_tenant(conn, tenant_id)
    queued = SeededDocument(id=uuid4(), job_id=uuid4())
    insert_document(conn, document_id=queued.id, tenant_id=tenant_id, status="queued")
    insert_job(
        conn,
        job_id=queued.job_id,
        tenant_id=tenant_id,
        document_id=queued.id,
        status="queued",
        run_after=now - timedelta(minutes=1),
    )
    chunk_ids = (uuid4(),) if other_model else ()
    expired = SeededDocument(id=uuid4(), job_id=uuid4(), chunk_ids=chunk_ids)
    insert_document(conn, document_id=expired.id, tenant_id=tenant_id, status="processing")
    for chunk_id in chunk_ids:
        insert_chunk(
            conn,
            chunk_id=chunk_id,
            tenant_id=tenant_id,
            document_id=expired.id,
            model=BAIT_OTHER_MODEL,
        )
    insert_job(
        conn,
        job_id=expired.job_id,
        tenant_id=tenant_id,
        document_id=expired.id,
        status="processing",
        attempts=1,
        locked_by="dead-worker",
        lease_expires_at=now - timedelta(minutes=5),
    )
    return JobBait(queued=queued, expired=expired)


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
    document = SeededDocument(id=uuid4(), job_id=uuid4(), chunk_ids=(uuid4(),))
    insert_document(
        conn, document_id=document.id, tenant_id=tenant_id, status="indexed", content=None
    )
    insert_chunk(conn, chunk_id=document.chunk_ids[0], tenant_id=tenant_id, document_id=document.id)
    insert_job(
        conn, job_id=document.job_id, tenant_id=tenant_id, document_id=document.id, status="done"
    )
    conversation = SeededConversation(
        id=uuid4(),
        message_id=uuid4(),
        llm_call_id=uuid4(),
        ticket_id=uuid4(),
        tool_call_id=uuid4(),
        refund_id=uuid4(),
        approval_id=uuid4(),
    )
    insert_conversation(
        conn, conversation_id=conversation.id, tenant_id=tenant_id, customer_id=customers[0].id
    )
    insert_message(
        conn,
        message_id=conversation.message_id,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
    )
    insert_llm_call(
        conn,
        llm_call_id=conversation.llm_call_id,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
    )
    insert_ticket(
        conn,
        ticket_id=conversation.ticket_id,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
        customer_id=customers[0].id,
    )
    insert_tool_call(
        conn,
        tool_call_id=conversation.tool_call_id,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
    )
    insert_refund(
        conn,
        refund_id=conversation.refund_id,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
        order_id=customers[0].orders[0].id,
        customer_id=customers[0].id,
    )
    insert_approval(
        conn,
        approval_id=conversation.approval_id,
        tenant_id=tenant_id,
        conversation_id=conversation.id,
        refund_id=conversation.refund_id,
    )
    return SeededTenant(
        id=tenant_id,
        slug=slug,
        customers=customers,
        expired_demo=expired,
        indexed_document=document,
        conversation=conversation,
    )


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


def insert_document(
    conn: psycopg.Connection,
    *,
    document_id: UUID,
    tenant_id: UUID,
    status: str,
    content: bytes | None = SHARED_CONTENT,
) -> None:
    """Insert one Markdown document with the shared title and hash; no uploader."""
    conn.execute(
        "INSERT INTO documents (id, tenant_id, title, filename, source_type, content,"
        " content_sha256, size_bytes, status)"
        " VALUES (%s, %s, %s, 'refunds.md', 'md', %s, %s, %s, %s)",
        (
            document_id,
            tenant_id,
            SHARED_TITLE,
            content,
            SHARED_SHA256,
            len(SHARED_CONTENT),
            status,
        ),
    )


def insert_chunk(
    conn: psycopg.Connection,
    *,
    chunk_id: UUID,
    tenant_id: UUID,
    document_id: UUID,
    ordinal: int = 0,
    model: str = FIXTURE_MODEL,
) -> None:
    """Insert one chunk containing "refunds"; separate IDs let a test mix tenants on purpose."""
    conn.execute(
        "INSERT INTO chunks (id, tenant_id, document_id, ordinal, text, embedding,"
        " embedding_model, metadata) VALUES (%s, %s, %s, %s, %s, %s::vector, %s,"
        ' \'{"headings": ["Returns and refunds"]}\')',
        (chunk_id, tenant_id, document_id, ordinal, CHUNK_TEXT, FIXTURE_VECTOR, model),
    )


def insert_job(
    conn: psycopg.Connection,
    *,
    job_id: UUID,
    tenant_id: UUID,
    document_id: UUID,
    status: str,
    attempts: int = 1,
    run_after: datetime | None = None,
    locked_by: str | None = None,
    lease_expires_at: datetime | None = None,
) -> None:
    """Insert one ingestion job; the IDs are separate so a test can mix tenants on purpose."""
    conn.execute(
        "INSERT INTO jobs (id, tenant_id, document_id, status, attempts, run_after, locked_by,"
        " lease_expires_at) VALUES (%s, %s, %s, %s, %s, coalesce(%s, now()), %s, %s)",
        (job_id, tenant_id, document_id, status, attempts, run_after, locked_by, lease_expires_at),
    )


def insert_conversation(
    conn: psycopg.Connection, *, conversation_id: UUID, tenant_id: UUID, customer_id: UUID
) -> None:
    """Insert one active conversation; separate IDs let a test mix tenants on purpose."""
    conn.execute(
        "INSERT INTO conversations (id, tenant_id, customer_id) VALUES (%s, %s, %s)",
        (conversation_id, tenant_id, customer_id),
    )


def insert_message(
    conn: psycopg.Connection,
    *,
    message_id: UUID,
    tenant_id: UUID,
    conversation_id: UUID,
    role: str = "user",
    content: str = SHARED_MESSAGE,
) -> None:
    """Insert one message with the shared text; separate IDs let a test mix tenants on purpose."""
    conn.execute(
        "INSERT INTO messages (id, tenant_id, conversation_id, role, content)"
        " VALUES (%s, %s, %s, %s, %s)",
        (message_id, tenant_id, conversation_id, role, content),
    )


def insert_llm_call(
    conn: psycopg.Connection, *, llm_call_id: UUID, tenant_id: UUID, conversation_id: UUID | None
) -> None:
    """Insert one successful answer call with the shared model and token counts."""
    conn.execute(
        "INSERT INTO llm_calls (id, tenant_id, conversation_id, role, provider, model,"
        " prompt_tokens, completion_tokens, usage_reported, latency_ms, status)"
        " VALUES (%s, %s, %s, 'answer', 'groq', %s, 1200, 80, true, 900, 'ok')",
        (llm_call_id, tenant_id, conversation_id, SHARED_LLM_MODEL),
    )


def insert_ticket(
    conn: psycopg.Connection,
    *,
    ticket_id: UUID,
    tenant_id: UUID,
    conversation_id: UUID,
    customer_id: UUID,
    category: str = "complaint",
) -> None:
    """Insert one open ticket with the shared summary; separate IDs let a test mix tenants."""
    conn.execute(
        "INSERT INTO tickets (id, tenant_id, conversation_id, customer_id, category, summary,"
        " transcript) VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            ticket_id,
            tenant_id,
            conversation_id,
            customer_id,
            category,
            SHARED_MESSAGE,
            f"user: {SHARED_MESSAGE}",
        ),
    )


def insert_tool_call(
    conn: psycopg.Connection,
    *,
    tool_call_id: UUID,
    tenant_id: UUID,
    conversation_id: UUID,
    tool_name: str = "lookup_order",
) -> None:
    """Insert one successful tool call for VO-10001; separate IDs let a test mix tenants."""
    conn.execute(
        "INSERT INTO tool_calls (id, tenant_id, conversation_id, tool_name, args, result_summary,"
        " status, latency_ms) VALUES (%s, %s, %s, %s, %s::jsonb, 'found VO-10001', 'ok', 12)",
        (tool_call_id, tenant_id, conversation_id, tool_name, '{"order_number": "VO-10001"}'),
    )


def insert_refund(
    conn: psycopg.Connection,
    *,
    refund_id: UUID,
    tenant_id: UUID,
    conversation_id: UUID,
    order_id: UUID,
    customer_id: UUID,
    status: str = "requested",
) -> None:
    """Insert one mock refund of $50.00; separate IDs let a test mix tenants on purpose."""
    conn.execute(
        "INSERT INTO refunds (id, tenant_id, conversation_id, order_id, customer_id,"
        " amount_cents, currency, reason, status) VALUES (%s, %s, %s, %s, %s, 5000, 'USD',"
        " 'Wrong size', %s)",
        (refund_id, tenant_id, conversation_id, order_id, customer_id, status),
    )


def insert_approval(
    conn: psycopg.Connection,
    *,
    approval_id: UUID,
    tenant_id: UUID,
    conversation_id: UUID,
    refund_id: UUID,
) -> None:
    """Insert one `pending` approval of the active conversation; separate IDs mix tenants."""
    conn.execute(
        "INSERT INTO approvals (id, tenant_id, conversation_id, refund_id, status,"
        " policy_result, prior_status) VALUES (%s, %s, %s, %s, 'pending', %s::jsonb, 'active')",
        (approval_id, tenant_id, conversation_id, refund_id, '{"eligible": true}'),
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
    conn.execute(f"TRUNCATE {ALL_TABLES}")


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
