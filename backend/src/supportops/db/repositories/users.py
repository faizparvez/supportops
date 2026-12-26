"""Users of one tenant, including the short-lived demo customers."""

from datetime import datetime
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import CursorResult, delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from supportops.db.models import Conversation, User


async def get_user(session: AsyncSession, tenant_id: UUID, user_id: UUID) -> User | None:
    """Load the signed-in user; None if the row is gone although the token is still valid."""
    query = select(User).where(User.tenant_id == tenant_id, User.id == user_id)
    return (await session.execute(query)).scalar_one_or_none()


async def get_user_by_email(session: AsyncSession, tenant_id: UUID, email: str) -> User | None:
    """Find a user to log in. The same email can exist in several tenants."""
    query = select(User).where(User.tenant_id == tenant_id, User.email == email.lower())
    return (await session.execute(query)).scalar_one_or_none()


async def create_demo_customer(
    session: AsyncSession, tenant_id: UUID, *, ip_hash: str, now: datetime, expires_at: datetime
) -> User:
    """Add a throwaway customer, so each demo visitor has data of their own (R26)."""
    user_id = uuid4()
    user = User(
        id=user_id,
        tenant_id=tenant_id,
        email=f"demo-{user_id}@veloura.example",
        role="customer",
        is_demo=True,
        expires_at=expires_at,
        ip_hash=ip_hash,
        created_at=now,
    )
    session.add(user)
    await session.flush()  # insert now: the copied orders' foreign key needs this row
    return user


async def recent_demo_signups(
    session: AsyncSession, tenant_id: UUID, *, ip_hash: str, since: datetime, limit: int
) -> list[datetime]:
    """Creation times of one IP's recent demo customers, newest first, for the hourly cap (R30)."""
    query = (
        select(User.created_at)
        .where(User.tenant_id == tenant_id, User.ip_hash == ip_hash, User.created_at > since)
        .order_by(User.created_at.desc())
        .limit(limit)
    )
    return list((await session.execute(query)).scalars())


async def expired_demo_conversation_ids(
    session: AsyncSession, tenant_id: UUID, *, now: datetime
) -> list[UUID]:
    """Ids of the conversations of expired demo users, read before the users are deleted.

    The graph's checkpoint tables sit outside RLS and don't cascade from users, so cleanup must
    name these threads itself before the delete removes the link to them.
    """
    query = (
        select(Conversation.id)
        .join(
            User,
            (User.tenant_id == Conversation.tenant_id) & (User.id == Conversation.customer_id),
        )
        .where(Conversation.tenant_id == tenant_id, User.is_demo, User.expires_at < now)
    )
    return list((await session.execute(query)).scalars())


async def delete_expired_demo_users(
    session: AsyncSession, tenant_id: UUID, *, now: datetime
) -> int:
    """Delete expired demo users and return how many. Their orders go by ON DELETE CASCADE.

    A user without expires_at is never deleted: comparing with NULL is not true (R33).
    """
    statement = delete(User).where(User.tenant_id == tenant_id, User.is_demo, User.expires_at < now)
    return cast("CursorResult[object]", await session.execute(statement)).rowcount
