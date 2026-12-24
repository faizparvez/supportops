"""The ownership guard: a conversation is loaded only for its own customer (AC4, R6, ADR-0011).

"Missing" and "someone else's" raise the same error, so a response can't tell them apart.
"""

from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from support.tenants import TwoTenants
from supportops.auth.dependencies import Principal
from supportops.auth.tokens import Role
from supportops.chat.ownership import (
    ConversationNotFound,
    OwnedConversation,
    load_owned_conversation,
)
from supportops.db.session import tenant_session

pytestmark = pytest.mark.integration


def customer(tenant_id: UUID, user_id: UUID) -> Principal:
    return Principal(tenant_id=tenant_id, user_id=user_id, role=Role.CUSTOMER)


# AC4 (customer A2 of the same tenant asks for A1's conversation)
async def test_another_customers_conversation_is_not_found(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    principal = customer(a.id, two_tenants.a2.id)

    async with tenant_session(app_engine, a.id) as session:
        with pytest.raises(ConversationNotFound):
            await load_owned_conversation(session, principal, a.conversation.id)


# AC4 (a customer of the other tenant, the PM app, asks for a Veloura conversation)
async def test_another_tenants_conversation_is_not_found(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    b = two_tenants.b
    principal = customer(b.id, two_tenants.b1.id)

    async with tenant_session(app_engine, b.id) as session:
        with pytest.raises(ConversationNotFound):
            await load_owned_conversation(session, principal, two_tenants.a.conversation.id)


async def test_a_missing_conversation_raises_the_same_error(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    async with tenant_session(app_engine, a.id) as session:
        with pytest.raises(ConversationNotFound):
            await load_owned_conversation(session, customer(a.id, two_tenants.a1.id), uuid4())


# AC4 (the owner gets their own conversation)
async def test_the_owner_gets_their_conversation(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a = two_tenants.a
    async with tenant_session(app_engine, a.id) as session:
        owned = await load_owned_conversation(
            session, customer(a.id, two_tenants.a1.id), a.conversation.id
        )

    assert owned == OwnedConversation(
        id=a.conversation.id, tenant_id=a.id, customer_id=two_tenants.a1.id, status="active"
    )


# Design: an admin sees every conversation of their own tenant (M7), never another tenant's
async def test_an_admin_is_limited_to_their_tenant(
    app_engine: AsyncEngine, two_tenants: TwoTenants
) -> None:
    a, b = two_tenants.a, two_tenants.b
    admin = Principal(tenant_id=a.id, user_id=uuid4(), role=Role.ADMIN)

    async with tenant_session(app_engine, a.id) as session:
        owned = await load_owned_conversation(session, admin, a.conversation.id)
        assert owned.id == a.conversation.id
        with pytest.raises(ConversationNotFound):
            await load_owned_conversation(session, admin, b.conversation.id)
