"""The refund database service: create the request, execute the mock, deliver the outcome
(spec 06, R18-R21, R25, R27, R28).

Each function is one transaction that either commits all of its rows or none, and each is safe
to run twice, because LangGraph re-runs a node after a resume or a crash.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from supportops.db.models import Refund
from supportops.db.repositories.approvals import complete, insert_approval, load_with_refund
from supportops.db.repositories.conversations import lock_status, set_status, touch_conversation
from supportops.db.repositories.messages import add_message
from supportops.db.repositories.refunds import insert_if_no_open, open_refunds_for_order
from supportops.db.repositories.tool_calls import record_tool_call
from supportops.db.session import tenant_session
from supportops.graph.tools import CustomerScope
from supportops.refunds.policy import OrderFacts, PolicyResult

logger = logging.getLogger(__name__)

MAX_REASON_CHARS = 500


@dataclass(frozen=True)
class Created:
    """A new refund, approval and "awaiting review" message were saved."""

    refund_id: UUID
    approval_id: UUID
    message_id: UUID


@dataclass(frozen=True)
class Replayed:
    """This conversation's own `requested` refund already exists; nothing was written."""

    refund_id: UUID
    approval_id: UUID


@dataclass(frozen=True)
class Conflict:
    """The order has an open refund from somewhere else (rule 5); nothing was written."""


RequestOutcome = Created | Replayed | Conflict


@dataclass(frozen=True)
class Executed:
    amount_cents: int


@dataclass(frozen=True)
class AlreadyExecuted:
    """An earlier run already executed this refund and logged it; this run wrote nothing."""


@dataclass(frozen=True)
class Refused:
    reason: str


ExecuteOutcome = Executed | AlreadyExecuted | Refused


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


async def request_refund(
    engine: AsyncEngine,
    scope: CustomerScope,
    conversation_id: UUID,
    order: OrderFacts,
    policy: PolicyResult,
    reason: str,
    reply_text: Callable[[UUID], str],
) -> RequestOutcome:
    """Save an eligible refund request for approval, all in one transaction.

    The refund, its pending approval, the `awaiting_approval` status, the audit row and the
    assistant message commit together or not at all. `reply_text` gets the refund id and returns
    the message, which is inserted only on `Created`, so a replay never says it twice.
    """
    started = time.perf_counter()
    reason = reason[:MAX_REASON_CHARS]
    async with tenant_session(engine, scope.tenant_id) as session:
        # The row lock makes two requests in one conversation take turns.
        current = await lock_status(session, scope.tenant_id, conversation_id)
        prior_status = current if current in ("active", "escalated") else "active"
        refund_id = await insert_if_no_open(
            session,
            scope.tenant_id,
            conversation_id=conversation_id,
            order_id=order.id,
            customer_id=scope.customer_id,
            amount_cents=policy.amount_cents,
            currency=order.currency,
            reason=reason,
        )
        if refund_id is None:
            open_refunds = await open_refunds_for_order(session, scope.tenant_id, order.id)
            own = next(
                (
                    r
                    for r in open_refunds
                    if r.conversation_id == conversation_id and r.status == "requested"
                ),
                None,
            )
            if own is None:
                return Conflict()
            approval = await insert_approval(
                session,
                scope.tenant_id,
                conversation_id=conversation_id,
                refund_id=own.id,
                policy_result=policy.as_json(),
                prior_status=prior_status,
            )
            return Replayed(refund_id=own.id, approval_id=approval.id)

        approval = await insert_approval(
            session,
            scope.tenant_id,
            conversation_id=conversation_id,
            refund_id=refund_id,
            policy_result=policy.as_json(),
            prior_status=prior_status,
        )
        await set_status(session, scope.tenant_id, conversation_id, "awaiting_approval")
        await record_tool_call(
            session,
            scope.tenant_id,
            conversation_id=conversation_id,
            tool_name="request_refund",
            args={"order_number": order.order_number},
            result_summary=f"refund requested for {order.order_number}, awaiting approval",
            status="ok",
            latency_ms=_elapsed_ms(started),
        )
        message = await add_message(
            session,
            scope.tenant_id,
            conversation_id,
            role="assistant",
            content=reply_text(refund_id),
            latency_ms=_elapsed_ms(started),
        )
        await touch_conversation(session, scope.tenant_id, conversation_id)
        return Created(refund_id=refund_id, approval_id=approval.id, message_id=message.id)


async def _log_refused(
    session: AsyncSession,
    tenant_id: UUID,
    conversation_id: UUID,
    approval_id: UUID,
    why: str,
    started: float,
) -> Refused:
    await record_tool_call(
        session,
        tenant_id,
        conversation_id=conversation_id,
        tool_name="execute_mock_refund",
        args={"approval_id": str(approval_id)},
        result_summary=why,
        status="refused",
        latency_ms=_elapsed_ms(started),
    )
    logger.warning("execute_mock_refund refused approval_id=%s: %s", approval_id, why)
    return Refused(reason=why)


async def execute_mock_refund(
    engine: AsyncEngine,
    tenant_id: UUID,
    approval_id: UUID,
    conversation_id: UUID,
    clock: Callable[[], datetime],
) -> ExecuteOutcome:
    """Move an approved refund to `executed`. The only code in the project that does.

    It trusts only the approval row, read here under RLS: the resume signal, the model and the
    request body are never consulted. The status update and its `ok` audit row are one
    transaction, so a crash between them leaves the refund `approved` for a clean retry. This
    is a mock: no money moves anywhere (R25).
    """
    started = time.perf_counter()
    async with tenant_session(engine, tenant_id) as session:
        loaded = await load_with_refund(session, tenant_id, approval_id)
        if loaded is None or loaded[0].conversation_id != conversation_id:
            return await _log_refused(
                session, tenant_id, conversation_id, approval_id, "approval not found", started
            )
        approval, refund = loaded
        if approval.status != "approved" or approval.decided_by is None:
            return await _log_refused(
                session, tenant_id, conversation_id, approval_id, "no approved decision", started
            )
        now = clock()
        amount = (
            await session.execute(
                update(Refund)
                .where(
                    Refund.tenant_id == tenant_id,
                    Refund.id == refund.id,
                    Refund.status == "approved",
                )
                .values(status="executed", executed_at=now, updated_at=now)
                .returning(Refund.amount_cents)
            )
        ).scalar_one_or_none()
        if amount is None:
            if refund.status == "executed":
                return AlreadyExecuted()
            return await _log_refused(
                session, tenant_id, conversation_id, approval_id, "refund is not approved", started
            )
        await record_tool_call(
            session,
            tenant_id,
            conversation_id=conversation_id,
            tool_name="execute_mock_refund",
            args={"approval_id": str(approval_id)},
            result_summary=f"mock refund of {amount} cents executed",
            status="ok",
            latency_ms=_elapsed_ms(started),
        )
    logger.info("mock refund executed refund_id=%s amount_cents=%s", refund.id, amount)
    return Executed(amount_cents=amount)


async def complete_outcome(
    engine: AsyncEngine, tenant_id: UUID, approval_id: UUID, text: str
) -> UUID | None:
    """Save the outcome message once and put the conversation back to its prior status.

    Returns the new message id, or None if an earlier run already completed this approval. The
    completion update, the message and the status change are one transaction.
    """
    message_id = uuid4()
    async with tenant_session(engine, tenant_id) as session:
        approval = await complete(session, tenant_id, approval_id, outcome_message_id=message_id)
        if approval is None:
            return None
        await add_message(
            session,
            tenant_id,
            approval.conversation_id,
            role="assistant",
            content=text,
            message_id=message_id,
        )
        await set_status(session, tenant_id, approval.conversation_id, approval.prior_status)
        await touch_conversation(session, tenant_id, approval.conversation_id)
        return message_id
