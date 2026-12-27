"""The tool-call log: one row per tool the graph ran, for the admin audit view (spec 06, R11)."""

from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import ToolCall


async def record_tool_call(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    conversation_id: UUID,
    tool_name: str,
    args: dict[str, Any],
    result_summary: str,
    status: str,
    latency_ms: int,
) -> UUID:
    """Log one tool invocation. The composite key refuses another tenant's conversation."""
    statement = (
        insert(ToolCall)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            tool_name=tool_name,
            args=args,
            result_summary=result_summary,
            status=status,
            latency_ms=latency_ms,
        )
        .returning(ToolCall.id)
    )
    return (await session.execute(statement)).scalar_one()


async def list_for_conversation(
    session: AsyncSession, tenant_id: UUID, conversation_id: UUID
) -> list[ToolCall]:
    """A conversation's tool calls, oldest first, the order the graph ran them."""
    query = (
        select(ToolCall)
        .where(ToolCall.tenant_id == tenant_id, ToolCall.conversation_id == conversation_id)
        .order_by(ToolCall.created_at, ToolCall.id)
    )
    return list((await session.execute(query)).scalars())
