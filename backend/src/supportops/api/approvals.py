"""The admin's approvals queue and decision route (spec 06, R24-R30, R33).

Tenant, admin and scope come from the session. The body carries only the decision and a reason:
a conversation or thread id in it is never read (AC17).
"""

import logging
import time
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from supportops.api.auth import AppSettings, Engine
from supportops.api.chat import LockEngine, Runner, Services
from supportops.auth.dependencies import Principal, require_role
from supportops.auth.scope import AdminScope, get_admin_scope
from supportops.auth.tokens import Role
from supportops.chat.ownership import OwnedConversation
from supportops.clock import Clock, get_clock
from supportops.db.repositories import approvals as approvals_repo
from supportops.db.repositories.tenants import get_tenant
from supportops.db.session import tenant_session
from supportops.refunds.decisions import (
    AlreadyDecided,
    ApprovalNotFound,
    Decision,
    ResumeFailed,
    ResumeInProgress,
    decide,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin/approvals", tags=["approvals"])

Admin = Annotated[Principal, Depends(require_role(Role.ADMIN))]
Scope = Annotated[AdminScope, Depends(get_admin_scope)]
Now = Annotated[Clock, Depends(get_clock)]


class ItemOut(BaseModel):
    sku: str
    name: str
    size: str | None
    qty: int
    price_cents: int
    final_sale: bool


class ApprovalOut(BaseModel):
    id: UUID
    status: str
    created_at: datetime
    decided_at: datetime | None
    decision_reason: str | None
    needs_retry: bool  # decided, but the customer has not been told yet: show Retry
    order_number: str
    currency: str
    amount_cents: int
    refund_reason: str
    refund_status: str
    items: list[ItemOut]
    policy_result: dict[str, Any]


@router.get("")
async def list_approvals(principal: Admin, scope: Scope, engine: Engine) -> list[ApprovalOut]:
    """Refunds waiting for a decision or for their outcome to reach the customer."""
    if scope.kind == "none":
        return []
    customer = scope.customer_id if scope.kind == "customer" else None
    async with tenant_session(engine, principal.tenant_id) as session:
        rows = await approvals_repo.list_open(session, principal.tenant_id, customer_id=customer)
    return [
        ApprovalOut(
            id=approval.id,
            status=approval.status,
            created_at=approval.created_at,
            decided_at=approval.decided_at,
            decision_reason=approval.decision_reason,
            needs_retry=approval.status != "pending",
            order_number=order.order_number,
            currency=refund.currency,
            amount_cents=refund.amount_cents,
            refund_reason=refund.reason,
            refund_status=refund.status,
            items=[
                ItemOut(
                    sku=i.sku,
                    name=i.name,
                    size=i.size,
                    qty=i.qty,
                    price_cents=i.price_cents,
                    final_sale=i.final_sale,
                )
                for i in order.items
            ],
            policy_result=approval.policy_result,
        )
        for approval, refund, order in rows
    ]


class DecisionIn(BaseModel):
    """Only these two fields: anything else in the JSON is ignored."""

    decision: Decision
    reason: str = Field(min_length=1, max_length=500)


class DecisionOut(BaseModel):
    approval_id: UUID
    status: str
    refund_status: str
    completed: bool


@router.post("/{approval_id}/decision")
async def decide_approval(
    approval_id: UUID,
    body: DecisionIn,
    principal: Admin,
    scope: Scope,
    engine: Engine,
    settings: AppSettings,
    services: Services,
    runner: Runner,
    lock_engine: LockEngine,
    clock: Now,
) -> DecisionOut:
    """Approve or reject a refund, then let the customer's paused conversation finish."""
    if runner is None:
        raise HTTPException(status_code=503, detail="Chat is not configured")
    async with tenant_session(engine, principal.tenant_id) as session:
        tenant = await get_tenant(session, principal.tenant_id)
    tenant_name = tenant.name if tenant is not None else ""
    tenant_settings = dict(tenant.settings) if tenant is not None else {}

    def context_for(conversation: OwnedConversation) -> Any:
        from supportops.graph.context import CallCounter, TurnContext

        return TurnContext(
            conversation=conversation,
            engine=engine,
            settings=settings,
            services=services,
            clock=clock,
            principal=None,  # an admin resume: no customer is present
            tenant_name=tenant_name,
            tenant_settings=tenant_settings,
            started=time.perf_counter(),
            calls=CallCounter(settings.chat_max_llm_calls_per_turn),
        )

    try:
        result = await decide(
            engine,
            lock_engine,
            runner,
            principal,
            scope,
            approval_id,
            body.decision,
            body.reason,
            context_for,
        )
    except ApprovalNotFound:
        raise HTTPException(status_code=404, detail="Not found") from None
    except AlreadyDecided:
        raise HTTPException(status_code=409, detail="already_decided") from None
    except ResumeInProgress:
        raise HTTPException(status_code=409, detail="resume_in_progress") from None
    except ResumeFailed:
        raise HTTPException(status_code=503, detail="resume_failed") from None
    return DecisionOut(
        approval_id=result.approval_id,
        status=result.status,
        refund_status=result.refund_status,
        completed=result.completed,
    )
