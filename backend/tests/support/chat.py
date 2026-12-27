"""Chat-turn test setup: indexed fake-embedded chunks in both tenants, and `ChatServices` built
from fakes, so the real retriever, wrappers, tracker and budget run against Postgres and only
the models are fake (spec 04, R54)."""

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine

from support.embedders import FakeEmbedder, fake_vector
from support.llms import intent_steps
from support.rerankers import FakeReranker
from support.settings import make_settings
from support.tenants import FIXTURE_MODEL, SeededUser, TwoTenants, set_tenant
from supportops.auth.dependencies import Principal
from supportops.auth.tokens import Role
from supportops.chat.handler import TurnRequest
from supportops.chat.ownership import OwnedConversation, load_owned_conversation
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.db.repositories.conversations import create_conversation
from supportops.db.session import tenant_session
from supportops.llm.factory import build_chain
from supportops.llm.pools import Pool
from supportops.retrieval.models import ModelCache

NOW = datetime(2026, 12, 22, 15, 30, tzinfo=UTC)
TODAY = datetime(2026, 12, 22, tzinfo=UTC)

CHAT_TEXTS = [
    "Returns are accepted within 30 days of delivery.",
    "Refunds take five to seven business days after we receive the return.",
    "Final-sale items can't be refunded.",
    "Standard delivery takes three to five business days.",
    "The Courtside Leather sneaker runs half a size small.",
    "Gift cards never expire.",
]

TENANT_NAME = "Tenant A"
TENANT_SETTINGS: dict[str, Any] = {
    "starter_questions": ["Q1?", "Q2?", "Q3?", "Q4?"],
    "support_contact": "help@tenant-a.example",
}


def chat_pool(n: int = 1, *, tokens: int = 100_000, requests: int = 100) -> Pool:
    return Pool(
        provider="groq", model=f"chat-model-{n}", daily_token_cap=tokens, daily_request_cap=requests
    )


def chat_classifier_pool(*, tokens: int = 100_000, requests: int = 100) -> Pool:
    """The classifier's own fake pool, so it never counts against the answer pools."""
    return Pool("groq", "chat-classifier", tokens, requests)


class SpyEmbedder(FakeEmbedder):
    """A fake embedder that remembers every text it embedded (the retriever's queries)."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return super().embed(texts)


def _vector_text(vector: list[float]) -> str:
    return "[" + ",".join(repr(v) for v in vector) + "]"


def add_chat_chunks(conn: psycopg.Connection, world: TwoTenants) -> dict[str, set[UUID]]:
    """The same texts in both tenants, so a missing tenant filter would find the other's rows."""
    ids: dict[str, set[UUID]] = {}
    for name, tenant in (("a", world.a), ("b", world.b)):
        ids[name] = set(tenant.indexed_document.chunk_ids)
        with conn.transaction():
            set_tenant(conn, tenant.id)
            for ordinal, text in enumerate(CHAT_TEXTS, start=10):
                chunk_id = uuid4()
                conn.execute(
                    "INSERT INTO chunks (id, tenant_id, document_id, ordinal, text, embedding,"
                    " embedding_model) VALUES (%s, %s, %s, %s, %s, %s::vector, %s)",
                    (
                        chunk_id,
                        tenant.id,
                        tenant.indexed_document.id,
                        ordinal,
                        text,
                        _vector_text(fake_vector(text)),
                        FIXTURE_MODEL,
                    ),
                )
                ids[name].add(chunk_id)
    return ids


def chat_settings(**overrides: Any) -> Settings:
    """Settings for a turn: a test Groq key, the reranker on, thresholds every chunk passes."""
    values: dict[str, Any] = {
        "groq_api_key": SecretStr("test-groq-key"),
        "google_api_key": None,
        "reranker_enabled": True,
        "abstain_min_rerank_score": -100.0,
        "abstain_min_cosine": -1.0,
    }
    values.update(overrides)
    return make_settings(**values)


def chat_services(
    settings: Settings,
    models: Sequence[BaseChatModel],
    *,
    pools: Sequence[Pool] | None = None,
    embedder: FakeEmbedder | None = None,
    reranker: FakeReranker | None = None,
    classifier: Runnable[Any, Any] | None = None,
    classifier_pool: Pool | None = None,
    agent: Runnable[Any, Any] | None = None,
    details: Runnable[Any, Any] | None = None,
) -> ChatServices:
    """ChatServices over fakes: the given models behind real BudgetedModel wrappers.

    The classifier defaults to a fake that says `question` on its own pool (`chat-classifier`),
    so tests written before the graph still reach `rag_answer`, and the answer pools keep
    counting only answers. The agent chain exists only when a test gives one.
    """
    chain_pools = (
        list(pools) if pools is not None else [chat_pool(n) for n in range(1, len(models) + 1)]
    )
    slots = list(zip(chain_pools, models, strict=True))
    cache = ModelCache(
        settings,
        embedder_factory=lambda: embedder or FakeEmbedder(),
        reranker_factory=lambda: reranker or FakeReranker(),
    )
    classifier_slot = classifier or intent_steps("question", repeat_last=True)
    classifier_chain = build_chain([(classifier_pool or chat_classifier_pool(), classifier_slot)])
    agent_chain = (
        build_chain([(Pool("groq", "chat-agent", 100_000, 100), agent)])
        if agent is not None
        else None
    )
    details_chain = (
        build_chain([(Pool("groq", "chat-details", 100_000, 100), details)])
        if details is not None
        else None
    )
    return ChatServices(
        models=cache,
        answer_chain=lambda: build_chain(slots),
        pools=lambda: list(chain_pools),
        classifier_chain=lambda: classifier_chain,
        agent_chain=(lambda: agent_chain) if agent_chain is not None else None,
        details_chain=(lambda: details_chain) if details_chain is not None else None,
    )


def principal_of(tenant_id: UUID, user: SeededUser) -> Principal:
    return Principal(tenant_id=tenant_id, user_id=user.id, role=Role.CUSTOMER)


async def new_conversation(
    engine: AsyncEngine, tenant_id: UUID, user: SeededUser
) -> OwnedConversation:
    """A fresh conversation for this customer, loaded through the ownership guard."""
    async with tenant_session(engine, tenant_id) as session:
        created = await create_conversation(session, tenant_id, customer_id=user.id)
    async with tenant_session(engine, tenant_id) as session:
        return await load_owned_conversation(session, principal_of(tenant_id, user), created.id)


def turn(
    conversation: OwnedConversation,
    user: SeededUser,
    content: str,
    *,
    tenant_name: str = TENANT_NAME,
    tenant_settings: dict[str, Any] | None = None,
) -> TurnRequest:
    return TurnRequest(
        conversation=conversation,
        principal=principal_of(conversation.tenant_id, user),
        content=content,
        started=time.perf_counter(),
        tenant_name=tenant_name,
        tenant_settings=tenant_settings if tenant_settings is not None else TENANT_SETTINGS,
    )


def messages_of(
    conn: psycopg.Connection, tenant_id: UUID, conversation_id: UUID
) -> list[dict[str, Any]]:
    """A conversation's messages, oldest first.

    The tenant is set for the read: on CI the owner is a normal role, so forced RLS hides every
    row without it (Neon's owner has BYPASSRLS). The explicit filter covers that case too.
    """
    with conn.transaction():
        set_tenant(conn, tenant_id)
        cursor = conn.execute(
            "SELECT id, role, content, citations, latency_ms, created_at FROM messages"
            " WHERE tenant_id = %s AND conversation_id = %s ORDER BY created_at, id",
            (tenant_id, conversation_id),
        )
        names = [column.name for column in cursor.description]
        return [dict(zip(names, row, strict=True)) for row in cursor]
