"""The signed-in customer's orders (R22)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.auth.dependencies import Principal, require_role
from supportops.auth.tokens import Role
from supportops.db.engine import require_engine
from supportops.db.repositories.orders import list_orders
from supportops.db.session import tenant_session

router = APIRouter(tags=["orders"])


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    name: str
    size: str | None
    qty: int
    price_cents: int
    final_sale: bool


class OrderOut(BaseModel):
    """The fields a customer may see: no tenant or customer ID."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    order_number: str
    status: str
    placed_at: datetime
    delivered_at: datetime | None
    total_cents: int
    currency: str
    items: list[OrderItemOut]


@router.get("/orders")
async def my_orders(
    principal: Annotated[Principal, Depends(require_role(Role.CUSTOMER))],
    engine: Annotated[AsyncEngine, Depends(require_engine)],
) -> list[OrderOut]:
    """Takes no tenant or customer ID: both come from the session, so neither can be forged."""
    async with tenant_session(engine, principal.tenant_id) as session:
        orders = await list_orders(session, principal.tenant_id, principal.user_id)
    return [OrderOut.model_validate(order) for order in orders]
