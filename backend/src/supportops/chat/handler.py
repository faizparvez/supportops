"""One chat turn, as a plain async generator of typed events (spec 04, R33-R37, R41, R42).

Save the question, retrieve, abstain in code if retrieval is weak, otherwise stream from the
model chain, check the citations in code, and save one assistant message. M4 replaces this
linear handler with a graph; the pieces it calls stay.
"""

import contextlib
import logging
import time
from collections.abc import AsyncGenerator, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import anyio
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import Principal
from supportops.chat.abstain import Thresholds, abstain_message, abstain_reason, human_offer
from supportops.chat.citations import Citation, check_citations
from supportops.chat.events import (
    ERROR_MESSAGES,
    AbstainReason,
    ChatEvent,
    CitationEvent,
    DoneEvent,
    ErrorCode,
    ErrorEvent,
    ReplaceEvent,
    SuggestionsEvent,
    TokenEvent,
)
from supportops.chat.ownership import OwnedConversation
from supportops.chat.prompt import HISTORY_MESSAGES, build_prompt
from supportops.chat.services import ChatServices
from supportops.config import Settings
from supportops.db.repositories.conversations import touch_conversation
from supportops.db.repositories.messages import add_message, recent_messages
from supportops.db.session import tenant_session
from supportops.demo.constants import STARTER_QUESTIONS
from supportops.llm.factory import stream_answer
from supportops.llm.tracker import BudgetExhausted, LlmCallTracker, ProviderError
from supportops.retrieval.retriever import ChunkRetriever

logger = logging.getLogger(__name__)

SUGGESTIONS = 3


@dataclass(frozen=True)
class TurnRequest:
    """A turn the route has already checked. Only the ownership guard makes OwnedConversation,
    so the check can't be skipped (ADR-0011). The tenant's name and settings come from the
    route's own read, so the handler doesn't read the tenant again."""

    conversation: OwnedConversation
    principal: Principal
    content: str
    started: float  # time.perf_counter() when the request arrived
    tenant_name: str
    tenant_settings: Mapping[str, Any]


@dataclass
class TurnResult:
    """The outcome, for the eval and tests, without parsing events."""

    abstained: bool = False
    reason: AbstainReason | None = None
    message_id: UUID | None = None
    llm_call_id: UUID | None = None


def _error(code: ErrorCode) -> ErrorEvent:
    return ErrorEvent(code=code, message=ERROR_MESSAGES[code])


async def answer_turn(
    request: TurnRequest,
    *,
    engine: AsyncEngine,
    settings: Settings,
    services: ChatServices,
    clock: Callable[[], datetime],
    result: TurnResult | None = None,
) -> AsyncGenerator[ChatEvent]:
    """Answer one customer message, yielding token → (citation… | replace) → suggestions → done,
    or a single error event. No assistant message is saved unless the turn completes."""
    result = result if result is not None else TurnResult()
    conversation = request.conversation
    tenant_id = conversation.tenant_id
    tracker: LlmCallTracker | None = None
    try:
        try:
            async with tenant_session(engine, tenant_id) as session:
                # History first, so the message being answered isn't part of it (R37).
                history = await recent_messages(
                    session, tenant_id, conversation.id, limit=HISTORY_MESSAGES
                )
                await add_message(
                    session, tenant_id, conversation.id, role="user", content=request.content
                )
            retriever = await ChunkRetriever.for_principal(
                request.principal, engine, services.models, settings
            )
            chunks = await retriever.retrieve(request.content)
        except Exception:
            logger.exception("Chat turn failed before the model call")
            yield _error("internal")
            return

        thresholds = Thresholds(
            min_rerank_score=settings.abstain_min_rerank_score,
            min_cosine=settings.abstain_min_cosine,
        )
        reason = abstain_reason(chunks, thresholds)
        if reason is not None:
            # Abstain before any model call: one token with the fixed text (R33).
            text = abstain_message(request.tenant_name)
            try:
                message_id = await _save_answer(engine, request, text, [])
            except Exception:
                logger.exception("Saving an abstention failed")
                yield _error("internal")
                return
            _fill(result, abstained=True, reason=reason, message_id=message_id)
            yield TokenEvent(text=text)
            for event in _finish(request, message_id, reason):
                yield event
            return

        prompt = build_prompt(
            chunks,
            history,
            request.content,
            history_max_tokens=settings.chat_history_max_tokens,
            prompt_max_tokens=settings.llm_prompt_max_tokens,
        )
        tracker = LlmCallTracker(
            engine,
            tenant_id=tenant_id,
            conversation_id=conversation.id,
            role="answer",
            estimate_tokens=prompt.estimated_tokens + settings.llm_answer_max_tokens,
            clock=clock,
            chain=services.pools(),
        )
        pieces: list[str] = []
        try:
            tokens = stream_answer(services.answer_chain(), prompt.messages, tracker)
            async with contextlib.aclosing(tokens) as stream:
                async for text in stream:
                    pieces.append(text)
                    yield TokenEvent(text=text)
        except BudgetExhausted:
            yield _error("budget_exhausted")
            return
        except ProviderError:
            yield _error("provider_error")
            return
        except Exception:
            # Building the chain (first turn) or writing the `ok` row can fail outside the
            # provider; without this the stream would end with no error event (R41).
            logger.exception("Chat turn failed during the model call")
            yield _error("internal")
            return
        result.llm_call_id = tracker.call_id

        answer = "".join(pieces)
        check = check_citations(answer, prompt.labels)
        try:
            if check.passed:
                message_id = await _save_answer(engine, request, check.text, check.cited)
            else:
                message_id = await _save_answer(
                    engine, request, abstain_message(request.tenant_name), []
                )
        except Exception:
            logger.exception("Saving the answer failed")
            yield _error("internal")
            return
        if check.passed:
            _fill(result, abstained=False, reason=None, message_id=message_id)
            for citation in check.cited:
                yield CitationEvent(
                    label=citation.label,
                    chunk_id=citation.chunk_id,
                    document_id=citation.document_id,
                    title=citation.title,
                    excerpt=citation.excerpt,
                )
            final_reason: AbstainReason | None = None
        else:
            # The rejected answer is never saved; the client swaps its text (R34).
            _fill(result, abstained=True, reason="citation_check", message_id=message_id)
            yield ReplaceEvent(text=abstain_message(request.tenant_name), reason="citation_check")
            final_reason = "citation_check"
        for event in _finish(request, message_id, final_reason):
            yield event
    finally:
        # A disconnect cancels us through an anyio scope: unshielded awaits here would be
        # cancelled too, and the reservation would stay held for the rest of the day (R42).
        if tracker is not None:
            with anyio.CancelScope(shield=True):
                try:
                    await tracker.release_open()
                    await tracker.record("error")  # writes only if nothing was recorded
                except Exception:
                    logger.exception("Cleaning up an interrupted chat turn failed")


def _fill(
    result: TurnResult, *, abstained: bool, reason: AbstainReason | None, message_id: UUID
) -> None:
    result.abstained, result.reason, result.message_id = abstained, reason, message_id


def _finish(
    request: TurnRequest, message_id: UUID, reason: AbstainReason | None
) -> list[ChatEvent]:
    """The closing events: up to three starter questions, the human offer if abstained, done."""
    starters = [str(q) for q in request.tenant_settings.get(STARTER_QUESTIONS, [])][:SUGGESTIONS]
    offer = human_offer(request.tenant_settings) if reason is not None else None
    return [
        SuggestionsEvent(items=starters, human_offer=offer),
        DoneEvent(message_id=message_id, abstained=reason is not None, reason=reason),
    ]


async def _save_answer(
    engine: AsyncEngine, request: TurnRequest, content: str, cited: list[Citation]
) -> UUID:
    """Save the assistant message and touch the conversation in one transaction."""
    conversation = request.conversation
    latency_ms = int((time.perf_counter() - request.started) * 1000)
    citations: list[dict[str, Any]] = [
        {
            "label": c.label,
            "chunk_id": str(c.chunk_id),
            "document_id": str(c.document_id),
            "title": c.title,
        }
        for c in cited
    ]
    async with tenant_session(engine, conversation.tenant_id) as session:
        message = await add_message(
            session,
            conversation.tenant_id,
            conversation.id,
            role="assistant",
            content=content,
            citations=citations,
            latency_ms=latency_ms,
        )
        await touch_conversation(session, conversation.tenant_id, conversation.id)
    return message.id
