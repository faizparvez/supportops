"""SQLAlchemy models: M1's four tables (spec 02), M2's ingestion tables (spec 03) and M3's
conversations, messages, LLM calls and rate counters (spec 04), plus tickets, tool calls, refunds and approvals (spec 06).

The migration is the source of truth for RLS and grants, which models can't express.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    MetaData,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from supportops.db.types import Vector

# bge-small-en-v1.5 vectors (ADR-0009); retrieval/embedder.py checks the model matches.
EMBEDDING_DIMENSION = 384
# Built here, not in Chunk: inside that class body, `text` is the chunk's text column.
EMPTY_JSONB = text("'{}'::jsonb")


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


class Document(Base):
    """An uploaded or seeded document. Its bytes are kept only until it is indexed or failed."""

    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_documents_tenant_id_id"),
        # MATCH SIMPLE: a NULL uploaded_by (seeded documents) skips the check.
        ForeignKeyConstraint(
            ["tenant_id", "uploaded_by"],
            ["users.tenant_id", "users.id"],
            name="fk_documents_uploaded_by",
        ),
        CheckConstraint("source_type IN ('md', 'pdf')", name="source_type"),
        CheckConstraint("status IN ('queued', 'processing', 'indexed', 'failed')", name="status"),
        CheckConstraint("size_bytes > 0", name="size_bytes"),
        Index("ix_documents_tenant_created", "tenant_id", text("created_at DESC")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_documents_tenant"))
    title: Mapped[str]
    filename: Mapped[str]
    source_type: Mapped[str]
    # NULL once the document reaches indexed or failed (ADR-0004, revised).
    content: Mapped[bytes | None]
    content_sha256: Mapped[str]
    size_bytes: Mapped[int]
    status: Mapped[str] = mapped_column(server_default=text("'queued'"), default="queued")
    # Only fixed messages from ingestion/errors.py, never exception text.
    error: Mapped[str | None]
    uploaded_by: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    indexed_at: Mapped[datetime | None]


class Chunk(Base):
    """One piece of a document, with its embedding and a full-text vector for hybrid search."""

    __tablename__ = "chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_chunks_document",
            ondelete="CASCADE",
        ),
        UniqueConstraint("document_id", "ordinal", name="uq_chunks_document_ordinal"),
        CheckConstraint("ordinal >= 0", name="ordinal"),
        Index("ix_chunks_tenant_document", "tenant_id", "document_id"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("ix_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    document_id: Mapped[UUID]
    ordinal: Mapped[int]
    text: Mapped[str]
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSION))
    embedding_model: Mapped[str]
    # Postgres computes it from text, so it can never disagree with the text.
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', text)", persisted=True)
    )
    # "metadata" is reserved on declarative classes, hence the attribute name.
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, server_default=EMPTY_JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Job(Base):
    """A background job: the queue is this table, claimed with FOR UPDATE SKIP LOCKED (ADR-0006)."""

    __tablename__ = "jobs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"],
            ["documents.tenant_id", "documents.id"],
            name="fk_jobs_document",
            ondelete="CASCADE",
        ),
        CheckConstraint("type IN ('ingest_document')", name="type"),
        CheckConstraint("status IN ('queued', 'processing', 'done', 'failed')", name="status"),
        CheckConstraint("attempts >= 0", name="attempts"),
        CheckConstraint("max_attempts >= 1", name="max_attempts"),
        Index("ix_jobs_claim", "tenant_id", "status", "run_after", "created_at"),
        Index("ix_jobs_tenant_document", "tenant_id", "document_id"),
        # At most one queued or processing job per document, enforced by the database.
        Index(
            "uq_jobs_one_active",
            "tenant_id",
            "document_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    type: Mapped[str] = mapped_column(
        server_default=text("'ingest_document'"), default="ingest_document"
    )
    document_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(server_default=text("'queued'"), default="queued")
    attempts: Mapped[int] = mapped_column(server_default=text("0"), default=0)
    max_attempts: Mapped[int] = mapped_column(server_default=text("3"), default=3)
    locked_by: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None]
    run_after: Mapped[datetime] = mapped_column(server_default=func.now())
    # Exception type and message, cut to 500 characters. Never returned by the API.
    last_error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Conversation(Base):
    """One customer's chat. Its tenant and customer always come from the session (R38)."""

    __tablename__ = "conversations"
    __table_args__ = (
        # Target of the composite foreign keys on messages and llm_calls (R2).
        UniqueConstraint("tenant_id", "id", name="uq_conversations_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_conversations_customer",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "status IN ('active', 'awaiting_approval', 'escalated', 'closed')", name="status"
        ),
        Index("ix_conversations_tenant_customer", "tenant_id", "customer_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id", name="fk_conversations_tenant")
    )
    customer_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(server_default=text("'active'"), default="active")
    # Filled by M4's intent classifier.
    intent_last: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Message(Base):
    """One turn of a conversation. Only answers that passed the citation check are saved (R37)."""

    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_messages_conversation",
            ondelete="CASCADE",
        ),
        CheckConstraint("role IN ('user', 'assistant', 'system_event')", name="role"),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="latency_ms"),
        CheckConstraint("jsonb_typeof(citations) = 'array'", name="citations_array"),
        Index(
            "ix_messages_tenant_conversation_created", "tenant_id", "conversation_id", "created_at"
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID]
    conversation_id: Mapped[UUID]
    role: Mapped[str]
    content: Mapped[str]
    # [{"label": 1, "chunk_id": ..., "document_id": ..., "title": ...}] (R3).
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default=text("'[]'::jsonb"), default=list
    )
    latency_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class LlmCall(Base):
    """One logical LLM call: the model that answered (or was refused), tokens and outcome (R22)."""

    __tablename__ = "llm_calls"
    __table_args__ = (
        # SET NULL on the conversation column only: the usage row and its tenant outlive the
        # conversation, so cost stays countable after demo cleanup (PostgreSQL 15+).
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_llm_calls_conversation",
            ondelete="SET NULL (conversation_id)",
        ),
        CheckConstraint("status IN ('ok', 'error', 'refused')", name="status"),
        CheckConstraint(
            "role IN ('answer', 'classifier', 'order_agent', 'collect_details')", name="role"
        ),
        CheckConstraint("prompt_tokens >= 0", name="prompt_tokens"),
        CheckConstraint("completion_tokens >= 0", name="completion_tokens"),
        Index("ix_llm_calls_tenant_created", "tenant_id", "created_at"),
        # Keeps the SET NULL cascade from scanning the whole table.
        Index("ix_llm_calls_tenant_conversation", "tenant_id", "conversation_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Its own key to tenants: conversation_id may be NULL, so the composite key can't cover it.
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_llm_calls_tenant"))
    conversation_id: Mapped[UUID | None]
    role: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    prompt_tokens: Mapped[int]
    completion_tokens: Mapped[int]
    # False when the provider sent no usage and the tokens are our estimate.
    usage_reported: Mapped[bool]
    latency_ms: Mapped[int | None]
    fallback_used: Mapped[bool] = mapped_column(server_default=text("false"), default=False)
    status: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RateCounter(Base):
    """A counter for one limit window: model pools, per-IP chat, login failures (R24, R25).

    No tenant_id and no RLS: keys are pool names or keyed hashes, never tenant data.
    """

    __tablename__ = "rate_counters"
    __table_args__ = (
        CheckConstraint(
            "scope IN ('llm_model_day', 'chat_ip_hour', 'chat_ip_day', 'login_ip',"
            " 'login_account', 'conversation_poll_ip_minute')",
            name="scope",
        ),
        CheckConstraint("count >= 0", name="count"),
        # A double release then fails loudly instead of creating budget.
        CheckConstraint("tokens_reserved >= 0", name="tokens_reserved"),
        CheckConstraint("tokens_used >= 0", name="tokens_used"),
        Index("ix_rate_counters_window", "window_start"),
    )

    scope: Mapped[str] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(primary_key=True)
    window_start: Mapped[datetime] = mapped_column(primary_key=True)
    count: Mapped[int] = mapped_column(server_default=text("0"), default=0)
    tokens_reserved: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), default=0)
    tokens_used: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), default=0)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Ticket(Base):
    """A human-follow-up request: complaint, "let me talk to a person" or a refund fallback (R9).

    One per (conversation, category), so a node that runs twice after a resume cannot file two.
    """

    __tablename__ = "tickets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_tickets_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_tickets_customer",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "category IN ('complaint', 'human_request', 'refund_request')", name="category"
        ),
        CheckConstraint("char_length(summary) <= 500", name="summary_length"),
        CheckConstraint("status IN ('open', 'closed')", name="status"),
        UniqueConstraint(
            "tenant_id", "conversation_id", "category", name="uq_tickets_conversation_category"
        ),
        UniqueConstraint("tenant_id", "id", name="uq_tickets_tenant_id_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_tickets_tenant"))
    conversation_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    category: Mapped[str]
    summary: Mapped[str]
    transcript: Mapped[str]
    status: Mapped[str] = mapped_column(server_default=text("'open'"), default="open")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class ToolCall(Base):
    """One tool the graph ran: name, arguments, short result and outcome. The admin audit log."""

    __tablename__ = "tool_calls"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_tool_calls_conversation",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "tool_name IN ('lookup_order', 'list_orders', 'create_ticket', 'request_refund',"
            " 'execute_mock_refund')",
            name="tool_name",
        ),
        CheckConstraint("jsonb_typeof(args) = 'object'", name="args_object"),
        CheckConstraint("char_length(result_summary) <= 500", name="result_summary_length"),
        CheckConstraint("status IN ('ok', 'error', 'refused')", name="status"),
        CheckConstraint("latency_ms >= 0", name="latency_ms"),
        Index(
            "ix_tool_calls_tenant_conversation_created",
            "tenant_id",
            "conversation_id",
            "created_at",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_tool_calls_tenant"))
    conversation_id: Mapped[UUID]
    tool_name: Mapped[str]
    args: Mapped[dict[str, Any]] = mapped_column(JSONB)
    result_summary: Mapped[str]
    status: Mapped[str]
    latency_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Refund(Base):
    """A mock refund of one order. `executed` is written only by refunds/service.py (R25)."""

    __tablename__ = "refunds"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "order_id"],
            ["orders.tenant_id", "orders.id"],
            name="fk_refunds_order",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_refunds_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["users.tenant_id", "users.id"],
            name="fk_refunds_customer",
            ondelete="CASCADE",
        ),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("char_length(reason) <= 500", name="reason_length"),
        CheckConstraint(
            "status IN ('requested', 'approved', 'rejected', 'executed')", name="status"
        ),
        CheckConstraint("mock", name="mock"),
        CheckConstraint("executed_at IS NULL OR status = 'executed'", name="executed_at"),
        UniqueConstraint("tenant_id", "id", name="uq_refunds_tenant_id_id"),
        # At most one live refund per order, in any conversation (R19).
        Index(
            "uq_refunds_one_open",
            "tenant_id",
            "order_id",
            unique=True,
            postgresql_where=text("status IN ('requested', 'approved', 'executed')"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_refunds_tenant"))
    conversation_id: Mapped[UUID]
    order_id: Mapped[UUID]
    customer_id: Mapped[UUID]
    amount_cents: Mapped[int]
    currency: Mapped[str]
    reason: Mapped[str]
    status: Mapped[str]
    mock: Mapped[bool] = mapped_column(server_default=text("true"), default=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now())
    executed_at: Mapped[datetime | None]


class Approval(Base):
    """The human decision on one refund, and whether its outcome reached the customer."""

    __tablename__ = "approvals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "refund_id"],
            ["refunds.tenant_id", "refunds.id"],
            name="fk_approvals_refund",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "conversation_id"],
            ["conversations.tenant_id", "conversations.id"],
            name="fk_approvals_conversation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "decided_by"],
            ["users.tenant_id", "users.id"],
            name="fk_approvals_decided_by",
        ),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="status"),
        CheckConstraint("prior_status IN ('active', 'escalated')", name="prior_status"),
        CheckConstraint("char_length(decision_reason) <= 500", name="decision_reason_length"),
        CheckConstraint(
            "(status = 'pending') = (decided_by IS NULL AND decided_at IS NULL)",
            name="decided_together",
        ),
        CheckConstraint(
            "(completed_at IS NULL) = (outcome_message_id IS NULL)",
            name="outcome_with_completion",
        ),
        CheckConstraint("completed_at IS NULL OR status <> 'pending'", name="completed_is_decided"),
        UniqueConstraint("refund_id", name="uq_approvals_refund_id"),
        Index("ix_approvals_tenant_completed_created", "tenant_id", "completed_at", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id", name="fk_approvals_tenant"))
    conversation_id: Mapped[UUID]
    refund_id: Mapped[UUID]
    status: Mapped[str] = mapped_column(server_default=text("'pending'"), default="pending")
    policy_result: Mapped[dict[str, Any]] = mapped_column(JSONB)
    prior_status: Mapped[str]
    decided_by: Mapped[UUID | None]
    decided_at: Mapped[datetime | None]
    decision_reason: Mapped[str | None]
    completed_at: Mapped[datetime | None]
    outcome_message_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
