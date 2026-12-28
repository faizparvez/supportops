"""Customer chat routes: start a conversation, send a message and stream the answer
(spec 04, R38-R42, D4).

The tenant and customer always come from the session's Principal. Neither route reads them from
a body, so a forged `tenant_id` or `customer_id` in the JSON is simply ignored (AC29).
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from sse_starlette import EventSourceResponse, ServerSentEvent
from starlette.background import BackgroundTask

from supportops.api.auth import AppSettings, Engine
from supportops.auth.dependencies import Principal, require_role
from supportops.auth.tokens import Role
from supportops.chat.events import to_sse
from supportops.chat.lock import ConversationLock, try_lock_conversation
from supportops.chat.ownership import (
    ConversationNotFound,
    OwnedConversation,
    load_owned_conversation,
)
from supportops.chat.services import ChatServices, build_chat_services
from supportops.chat.steps import Step, steps_by_message
from supportops.clock import Clock, get_clock
from supportops.config import Settings
from supportops.db.repositories.conversations import (
    count_conversations,
    create_conversation,
    list_conversations,
)
from supportops.db.repositories.messages import list_messages
from supportops.db.repositories.tenants import get_tenant
from supportops.db.repositories.tool_calls import list_for_conversation as list_tool_calls
from supportops.db.session import tenant_session
from supportops.demo.client_ip import hashed_client_ip
from supportops.graph.runner import GraphRunner
from supportops.llm.budget import chain_has_room, seconds_until_next_utc_day
from supportops.llm.pools import max_call_tokens
from supportops.ratelimit.limits import LimitReached, count_chat_message, count_conversation_poll

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])

Customer = Annotated[Principal, Depends(require_role(Role.CUSTOMER))]
Now = Annotated[Clock, Depends(get_clock)]

# Statuses that refuse a new message, with the 409 detail the SPA reads.
REFUSED_STATUSES = {"awaiting_approval": "awaiting_approval", "closed": "conversation_closed"}

# Logged once per process, so a missing key doesn't flood the log with one line per message.
_missing_key_logged = False


def get_chat_services(request: Request) -> ChatServices:
    """The app's chat services, built on the first chat request (tests pass fakes to create_app).

    Building them is cheap (the chain and models load later still), but doing it here keeps
    apps that never chat, such as the worker's tests, from touching them at all.
    """
    services: ChatServices | None = request.app.state.chat_services
    if services is None:
        services = build_chat_services(request.app.state.settings, request.app.state.models)
        request.app.state.chat_services = services
    return services


Services = Annotated[ChatServices, Depends(get_chat_services)]


def get_graph_runner(request: Request) -> GraphRunner | None:
    """The app's graph runner, or None when CHECKPOINT_DATABASE_URL isn't set."""
    runner: GraphRunner | None = request.app.state.graph_runner
    return runner


Runner = Annotated[GraphRunner | None, Depends(get_graph_runner)]


def get_lock_engine(request: Request) -> AsyncEngine:
    """The engine for conversation-lock connections (503 when the app has no database)."""
    engine: AsyncEngine | None = request.app.state.lock_engine
    if engine is None:
        raise HTTPException(status_code=503, detail="Chat is not configured")
    return engine


LockEngine = Annotated[AsyncEngine, Depends(get_lock_engine)]


class ConversationStarted(BaseModel):
    id: UUID
    starter_questions: list[str]


def starter_questions(tenant_settings: dict[str, Any]) -> list[str]:
    """The tenant's starter questions, ignoring anything that isn't a string."""
    questions = tenant_settings.get("starter_questions", [])
    if not isinstance(questions, list):
        return []
    return [question for question in questions if isinstance(question, str)]


@router.post("/conversations", status_code=201)
async def start_conversation(
    principal: Customer, engine: Engine, settings: AppSettings
) -> ConversationStarted:
    """Start a conversation for the signed-in customer, up to a per-customer cap (D4).

    The customer's own `users` row is locked first, so two parallel requests from the same
    customer queue up and the count they read can't be stale: the cap can't be passed by racing.
    """
    tenant_id, customer_id = principal.tenant_id, principal.user_id
    async with tenant_session(engine, tenant_id) as session:
        locked = await session.execute(
            text("SELECT 1 FROM users WHERE tenant_id = :tenant AND id = :customer FOR UPDATE"),
            {"tenant": tenant_id, "customer": customer_id},
        )
        if locked.first() is None:
            # A valid session for a user who is gone (e.g. a purged demo customer).
            raise HTTPException(status_code=401, detail="Not authenticated")
        existing = await count_conversations(session, tenant_id, customer_id=customer_id)
        if existing >= settings.chat_max_conversations_per_customer:
            logger.info("Conversation cap reached")
            raise HTTPException(status_code=429, detail="Too many conversations")
        conversation = await create_conversation(session, tenant_id, customer_id=customer_id)
        tenant = await get_tenant(session, tenant_id)
    questions = starter_questions(tenant.settings) if tenant is not None else []
    return ConversationStarted(id=conversation.id, starter_questions=questions)


class ConversationSummary(BaseModel):
    id: UUID
    status: str
    created_at: datetime
    updated_at: datetime


class MessageOut(BaseModel):
    id: UUID
    role: str
    content: str
    citations: list[dict[str, Any]]
    created_at: datetime
    steps: list[Step]


class ConversationDetail(BaseModel):
    id: UUID
    status: str
    starter_questions: list[str]
    messages: list[MessageOut]


async def _count_poll(
    request: Request, engine: AsyncEngine, settings: Settings, now: Clock
) -> None:
    """Apply the history routes' own limit: 429 with `Retry-After`, never the chat's counters."""
    try:
        await count_conversation_poll(
            engine, settings, ip_hash=hashed_client_ip(request, settings), now=now()
        )
    except LimitReached as limit:
        raise HTTPException(
            status_code=429,
            detail="Too many requests",
            headers={"Retry-After": str(limit.retry_after)},
        ) from None


@router.get("/conversations")
async def list_my_conversations(
    request: Request, principal: Customer, engine: Engine, settings: AppSettings, clock: Now
) -> list[ConversationSummary]:
    """The signed-in customer's conversations, newest first, so the page can reopen one (R14)."""
    await _count_poll(request, engine, settings, clock)
    async with tenant_session(engine, principal.tenant_id) as session:
        rows = await list_conversations(session, principal.tenant_id, customer_id=principal.user_id)
    return [
        ConversationSummary(
            id=row.id, status=row.status, created_at=row.created_at, updated_at=row.updated_at
        )
        for row in rows
    ]


@router.get("/conversations/{conversation_id}")
async def get_my_conversation(
    conversation_id: UUID,
    request: Request,
    principal: Customer,
    engine: Engine,
    settings: AppSettings,
    clock: Now,
) -> ConversationDetail:
    """One of the caller's conversations with its saved messages and status.

    The page reloads and polls this while a refund waits for review. It reads the `messages`
    table, not the checkpoint, so a poll never touches graph state. The same 404 covers a
    missing conversation and someone else's (ADR-0011).
    """
    await _count_poll(request, engine, settings, clock)
    async with tenant_session(engine, principal.tenant_id) as session:
        try:
            conversation = await load_owned_conversation(session, principal, conversation_id)
        except ConversationNotFound:
            raise HTTPException(status_code=404, detail="Not found") from None
        messages = await list_messages(session, principal.tenant_id, conversation.id)
        # Read after the ownership check, in the same tenant session as the messages.
        calls = await list_tool_calls(session, principal.tenant_id, conversation.id)
        tenant = await get_tenant(session, principal.tenant_id)
    steps = steps_by_message(messages, calls)
    return ConversationDetail(
        id=conversation.id,
        status=conversation.status,
        starter_questions=starter_questions(tenant.settings) if tenant is not None else [],
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                content=m.content,
                citations=list(m.citations),
                created_at=m.created_at,
                steps=steps.get(m.id, []),
            )
            for m in messages
        ],
    )


class MessageIn(BaseModel):
    """Only `content`: extra JSON fields such as `tenant_id` are ignored (AC29, AC30)."""

    content: str = Field(min_length=1, max_length=4000)


@router.post("/chat/{conversation_id}/messages")
async def send_message(
    conversation_id: UUID,
    body: MessageIn,
    request: Request,
    principal: Customer,
    engine: Engine,
    settings: AppSettings,
    services: Services,
    runner: Runner,
    lock_engine: LockEngine,
    clock: Now,
) -> EventSourceResponse:
    """Answer one customer message as a Server-Sent Events stream (R39-R42).

    Every refusal (404, 409, 429, 503) happens here, before the stream starts, before any
    message row is written and before any model is built. Once the 200 is sent, problems can
    only be reported as an `error` event inside the stream.
    """
    started = time.perf_counter()
    if len(body.content) > settings.chat_max_message_chars:
        raise HTTPException(status_code=422, detail="Message is too long")
    if not body.content.strip():
        raise HTTPException(status_code=422, detail="Message is empty")

    async with tenant_session(engine, principal.tenant_id) as session:
        try:
            conversation = await load_owned_conversation(session, principal, conversation_id)
        except ConversationNotFound:
            # The same answer for "missing" and "someone else's" (R6, ADR-0011).
            raise HTTPException(status_code=404, detail="Not found") from None
        # `escalated` still chats (R10): a person was asked for, not the conversation closed.
        if conversation.status in REFUSED_STATUSES:
            raise HTTPException(status_code=409, detail=REFUSED_STATUSES[conversation.status])
        tenant = await get_tenant(session, principal.tenant_id)
    tenant_name = tenant.name if tenant is not None else ""
    tenant_settings = dict(tenant.settings) if tenant is not None else {}

    now = clock()
    try:
        await count_chat_message(
            engine, settings, ip_hash=hashed_client_ip(request, settings), now=now
        )
    except LimitReached as limit:
        logger.info("Chat limit reached")
        raise HTTPException(
            status_code=429,
            detail="Too many messages",
            headers={"Retry-After": str(limit.retry_after)},
        ) from None

    if not await chain_has_room(
        engine, services.pools(), tokens=max_call_tokens(settings), now=now
    ):
        logger.info("Chat refused: every model pool is full for today")
        raise HTTPException(
            status_code=429,
            detail="budget_exhausted",
            headers={"Retry-After": str(seconds_until_next_utc_day(now))},
        )

    if settings.groq_api_key is None:
        _log_missing_key()
        raise HTTPException(status_code=503, detail="Chat is not configured")
    if runner is None:
        raise HTTPException(status_code=503, detail="Chat is not configured")

    # The lock comes after every refusal above, so a refused request never opens a connection.
    lock = await try_lock_conversation(lock_engine, conversation.id)
    if lock is None:
        raise HTTPException(status_code=409, detail="conversation_busy")
    try:
        # A refund turn may have just ended in `awaiting_approval` between the first read and
        # the lock. Nothing has been saved yet, so refusing here costs nothing (R23).
        async with tenant_session(engine, principal.tenant_id) as session:
            try:
                conversation = await load_owned_conversation(session, principal, conversation_id)
            except ConversationNotFound:
                raise HTTPException(status_code=404, detail="Not found") from None
        if conversation.status in REFUSED_STATUSES:
            raise HTTPException(status_code=409, detail=REFUSED_STATUSES[conversation.status])
    except BaseException:
        await lock.release()
        raise

    events = _stream(
        runner,
        conversation,
        principal,
        body.content,
        started=started,
        tenant_name=tenant_name,
        tenant_settings=tenant_settings,
        engine=engine,
        settings=settings,
        services=services,
        clock=clock,
        lock=lock,
    )
    return EventSourceResponse(
        events,
        ping=15,
        # If the stream never starts (the client left first), the generator's `finally` never
        # runs, so the response's own cleanup frees the lock. Release is idempotent.
        background=BackgroundTask(lock.release),
        # Proxies such as nginx would otherwise buffer the stream and deliver it all at the end.
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )


async def _stream(
    runner: GraphRunner,
    conversation: OwnedConversation,
    principal: Principal,
    content: str,
    *,
    started: float,
    tenant_name: str,
    tenant_settings: dict[str, Any],
    engine: AsyncEngine,
    settings: Settings,
    services: ChatServices,
    clock: Clock,
    lock: ConversationLock,
) -> AsyncIterator[ServerSentEvent]:
    """The turn's events as SSE. The graph's types are imported here, on the first turn, so
    `import supportops.main` never loads LangChain (R14)."""
    from supportops.graph.context import CallCounter, TurnContext
    from supportops.graph.runner import TurnInput

    context = TurnContext(
        conversation=conversation,
        engine=engine,
        settings=settings,
        services=services,
        clock=clock,
        principal=principal,
        tenant_name=tenant_name,
        tenant_settings=tenant_settings,
        started=started,
        calls=CallCounter(settings.chat_max_llm_calls_per_turn),
    )
    try:
        async for event in runner.run_turn(conversation, TurnInput(content=content), context):
            yield to_sse(event)
    except asyncio.CancelledError:
        # The client went away; the handler's shielded cleanup has released the budget (R42).
        logger.info("Chat stream cancelled")
        raise
    finally:
        await lock.release()


def _log_missing_key() -> None:
    global _missing_key_logged
    if not _missing_key_logged:
        logger.warning("GROQ_API_KEY is not set; chat answers 503")
        _missing_key_logged = True
