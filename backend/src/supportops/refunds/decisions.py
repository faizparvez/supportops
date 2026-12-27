"""An admin's decision on a refund: save it first, then wake the paused graph (spec 06, R24-R30).

The order of the steps is the safety property. The decision is committed in its own transaction
before the graph runs, so a crash or a failed resume never loses it and never lets the admin
decide twice. Retrying the same decision only finishes the work that is left.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import Principal
from supportops.auth.scope import AdminScope
from supportops.chat.lock import try_lock_conversation
from supportops.chat.ownership import (
    ConversationNotFound,
    OwnedConversation,
    load_owned_conversation,
)
from supportops.db.models import Approval, Order, Refund
from supportops.db.repositories import approvals as approvals_repo
from supportops.db.repositories.orders import get_order
from supportops.db.session import tenant_session
from supportops.graph.context import TurnContext
from supportops.graph.runner import DecidedApproval, GraphRunner

logger = logging.getLogger(__name__)


class Decision(StrEnum):
    """What the admin chose; the values are what the API accepts."""

    APPROVE = "approve"
    REJECT = "reject"


STATUS_OF = {Decision.APPROVE: "approved", Decision.REJECT: "rejected"}


class ApprovalNotFound(Exception):
    """Missing, another tenant's or outside the admin's scope: one error for all three (404)."""


class AlreadyDecided(Exception):
    """The approval already has the opposite decision (409)."""


class ResumeInProgress(Exception):
    """Another request holds the conversation's lock right now (409)."""


class ResumeFailed(Exception):
    """The decision is saved but the graph did not finish; repeating the request retries (503)."""


@dataclass(frozen=True)
class DecisionResult:
    """What the admin's page needs back."""

    approval_id: UUID
    status: str
    refund_status: str
    completed: bool


async def _load(
    engine: AsyncEngine, principal: Principal, scope: AdminScope, approval_id: UUID
) -> tuple[Approval, Refund, Order, OwnedConversation]:
    """The approval, its refund and order, and the conversation, or ApprovalNotFound.

    The conversation id comes from the approval row, never from the request, and goes through
    the ownership guard like every other path to graph state (ADR-0011).
    """
    async with tenant_session(engine, principal.tenant_id) as session:
        pair = await approvals_repo.load_with_refund(session, principal.tenant_id, approval_id)
        if pair is None or scope.kind == "none":
            raise ApprovalNotFound
        approval, refund = pair
        if scope.kind == "customer" and refund.customer_id != scope.customer_id:
            raise ApprovalNotFound
        order = await get_order(session, principal.tenant_id, refund.customer_id, refund.order_id)
        if order is None:
            raise ApprovalNotFound
        try:
            owned = await load_owned_conversation(session, principal, approval.conversation_id)
        except ConversationNotFound:
            raise ApprovalNotFound from None
    return approval, refund, order, owned


async def _result(engine: AsyncEngine, tenant_id: UUID, approval_id: UUID) -> DecisionResult:
    """Read the approval and refund as they are now."""
    async with tenant_session(engine, tenant_id) as session:
        pair = await approvals_repo.load_with_refund(session, tenant_id, approval_id)
    if pair is None:
        raise ApprovalNotFound
    approval, refund = pair
    return DecisionResult(
        approval_id=approval.id,
        status=approval.status,
        refund_status=refund.status,
        completed=approval.completed_at is not None,
    )


async def decide(
    engine: AsyncEngine,
    lock_engine: AsyncEngine,
    runner: GraphRunner,
    principal: Principal,
    scope: AdminScope,
    approval_id: UUID,
    decision: Decision,
    reason: str,
    context_for: Callable[[OwnedConversation], TurnContext],
) -> DecisionResult:
    """Record the admin's decision, then carry the refund to its end. Safe to repeat.

    `context_for` builds the graph's dependencies once the conversation has been loaded through
    the ownership guard, because the context holds that conversation.
    """
    tenant_id, wanted = principal.tenant_id, STATUS_OF[decision]
    approval, _refund, order, owned = await _load(engine, principal, scope, approval_id)

    if approval.status == "pending":
        async with tenant_session(engine, tenant_id) as session:
            made = await approvals_repo.decide(
                session,
                tenant_id,
                approval_id,
                status=wanted,
                decided_by=principal.user_id,
                reason=reason,
                now=datetime.now(UTC),
            )
        if not made:  # another admin decided between our read and our update
            approval = (await _load(engine, principal, scope, approval_id))[0]
    if approval.status not in ("pending", wanted):
        raise AlreadyDecided
    current = await _result(engine, tenant_id, approval_id)
    if current.status != wanted:
        raise AlreadyDecided
    if current.completed:
        return current  # nothing left to do: no lock, no graph (E2)

    lock = await try_lock_conversation(lock_engine, owned.id)
    if lock is None:
        raise ResumeInProgress
    try:
        # Read again under the lock: the status may have moved since the first read.
        owned = (await _load(engine, principal, scope, approval_id))[3]
        outcome = await runner.resume(
            owned,
            DecidedApproval(
                id=approval_id,
                conversation_id=owned.id,
                order_number=order.order_number,
                status="approved" if wanted == "approved" else "rejected",
            ),
            context_for(owned),
        )
        logger.info("approval %s resumed: %s", approval_id, outcome)
    except Exception:
        logger.exception("Resuming approval %s failed; the decision is saved", approval_id)
        raise ResumeFailed from None
    finally:
        await lock.release()
    return await _result(engine, tenant_id, approval_id)
