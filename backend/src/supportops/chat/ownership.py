"""The ownership guard: the only way to get a conversation the handler will accept (ADR-0011).

RLS keeps tenants apart, but not two customers of the same tenant. This check does that, and
`answer_turn` accepts only the `OwnedConversation` it returns, so it can't be skipped.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from supportops.auth.dependencies import Principal
from supportops.auth.tokens import Role
from supportops.db.repositories.conversations import get_conversation


class ConversationNotFound(Exception):
    """Missing or not the caller's: one error, so a response can't reveal which (R6)."""


@dataclass(frozen=True)
class OwnedConversation:
    """A conversation the caller is allowed to use."""

    id: UUID
    tenant_id: UUID
    customer_id: UUID
    status: str


async def load_owned_conversation(
    session: AsyncSession, principal: Principal, conversation_id: UUID
) -> OwnedConversation:
    """Load a conversation for this caller, or raise ConversationNotFound.

    A customer gets only their own; an admin any of their tenant's (for M7's dashboard).
    """
    conversation = await get_conversation(session, principal.tenant_id, conversation_id)
    if conversation is None:
        raise ConversationNotFound
    if principal.role != Role.ADMIN and conversation.customer_id != principal.user_id:
        raise ConversationNotFound
    return OwnedConversation(
        id=conversation.id,
        tenant_id=conversation.tenant_id,
        customer_id=conversation.customer_id,
        status=conversation.status,
    )
