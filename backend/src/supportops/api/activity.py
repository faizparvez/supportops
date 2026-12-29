"""The admin activity log: what the agent did, from the `tool_calls` table.

Tenant, admin and scope come from the session, exactly as for the approvals queue. A row
exposes only the order number from a call's arguments: the rest (a refund reason, free text)
stays in the database.
"""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from supportops.api.auth import Engine
from supportops.auth.dependencies import Principal, require_role
from supportops.auth.scope import AdminScope, get_admin_scope
from supportops.auth.tokens import Role
from supportops.db.repositories import tool_calls as tool_calls_repo
from supportops.db.session import tenant_session

router = APIRouter(prefix="/admin/activity", tags=["activity"])

Admin = Annotated[Principal, Depends(require_role(Role.ADMIN))]
Scope = Annotated[AdminScope, Depends(get_admin_scope)]


class ActivityOut(BaseModel):
    id: UUID
    created_at: datetime
    tool_name: str
    status: str
    result_summary: str
    latency_ms: int
    order_number: str | None


@router.get("")
async def list_activity(principal: Admin, scope: Scope, engine: Engine) -> list[ActivityOut]:
    """The latest 50 tool calls the admin may see, newest first."""
    if scope.kind == "none":
        return []
    customer = scope.customer_id if scope.kind == "customer" else None
    async with tenant_session(engine, principal.tenant_id) as session:
        rows = await tool_calls_repo.list_recent(session, principal.tenant_id, customer_id=customer)
    return [
        ActivityOut(
            id=row.id,
            created_at=row.created_at,
            tool_name=row.tool_name,
            status=row.status,
            result_summary=row.result_summary,
            latency_ms=row.latency_ms,
            # args is free-form JSON: only a string order number is shown, never the rest.
            order_number=number
            if isinstance((number := row.args.get("order_number")), str)
            else None,
        )
        for row in rows
    ]
