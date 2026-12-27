"""Which approvals an admin may see and decide (R30, AC22, AC38)."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import (
    Principal,
    get_session_claims,
    not_authenticated,
    require_role,
)
from supportops.auth.tokens import Role, SessionClaims
from supportops.db.engine import require_engine
from supportops.db.models import User
from supportops.db.repositories.users import get_user
from supportops.db.session import tenant_session


@dataclass(frozen=True)
class AdminScope:
    """`tenant`: every approval in the tenant. `customer`: one demo customer's. `none`: nothing."""

    kind: Literal["tenant", "customer", "none"]
    customer_id: UUID | None = None


def is_usable_demo_customer(customer: User | None, now: datetime) -> bool:
    """A demo scope may only point at a live demo customer of this tenant."""
    return (
        customer is not None
        and customer.role == Role.CUSTOMER
        and customer.is_demo
        and (customer.expires_at is None or customer.expires_at > now)
    )


async def get_admin_scope(
    principal: Annotated[Principal, Depends(require_role(Role.ADMIN))],
    claims: Annotated[SessionClaims | None, Depends(get_session_claims)],
    engine: Annotated[AsyncEngine, Depends(require_engine)],
) -> AdminScope:
    """Decide the scope from the admin's row and the token's claim, never from the request.

    Why: the public demo admin is shared, so it must not see other visitors' refunds. A real
    admin is not demo and sees the tenant; the demo admin sees only the customer they came from.
    """
    async with tenant_session(engine, principal.tenant_id) as session:
        admin = await get_user(session, principal.tenant_id, principal.user_id)
        if admin is None:
            raise not_authenticated()
        if not admin.is_demo:
            return AdminScope("tenant")
        if claims is None or claims.demo_customer_id is None:
            return AdminScope("none")
        customer = await get_user(session, principal.tenant_id, claims.demo_customer_id)
    if not is_usable_demo_customer(customer, datetime.now(UTC)):
        raise not_authenticated()
    return AdminScope("customer", claims.demo_customer_id)
