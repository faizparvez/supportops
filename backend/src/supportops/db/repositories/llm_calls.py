"""One row per logical LLM call: which model answered, tokens and outcome (spec 04, R22, R23)."""

from uuid import UUID, uuid4

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import LlmCall


async def record_llm_call(
    session: AsyncSession,
    tenant_id: UUID,
    *,
    conversation_id: UUID | None,
    role: str,
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    usage_reported: bool,
    latency_ms: int | None,
    fallback_used: bool,
    status: str,
) -> UUID:
    """Write the call's one usage row, the source of the admin cost view (M7)."""
    statement = (
        insert(LlmCall)
        .values(
            id=uuid4(),
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            role=role,
            provider=provider,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            usage_reported=usage_reported,
            latency_ms=latency_ms,
            fallback_used=fallback_used,
            status=status,
        )
        .returning(LlmCall.id)
    )
    return (await session.execute(statement)).scalar_one()
