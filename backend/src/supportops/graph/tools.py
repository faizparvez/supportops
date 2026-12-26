"""The order tools' schemas and the customer scope (spec 06, R7, R8).

Two kinds of values never mix. The model fills in `LookupOrderArgs` and `ListOrdersArgs`: only
business arguments, nothing that says whose data to read. Who the customer is comes from
`CustomerScope`, built from the checkpointed state in code. If a model passes `tenant_id` or
`customer_id` anyway, the executor drops them (`INJECTED_KEYS`), so a prompt injection cannot
widen what a tool reads.

The tool functions and `run_tool` are added in a later task; this module holds the contract.
"""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

OrderStatus = Literal["processing", "shipped", "delivered", "cancelled", "returned"]


class LookupOrderArgs(BaseModel):
    """Look up one order of the signed-in customer by its order number, for example VO-10001."""

    # The title becomes the tool's name in the provider's schema (not the class name).
    model_config = ConfigDict(title="lookup_order")

    order_number: str = Field(max_length=32, description="The order number, such as VO-10001.")


class ListOrdersArgs(BaseModel):
    """List the signed-in customer's recent orders, newest first, optionally by status."""

    model_config = ConfigDict(title="list_orders")

    status: OrderStatus | None = Field(default=None, description="Only orders in this status.")
    limit: int = Field(default=5, ge=1, le=10, description="How many orders, at most 10.")


@dataclass(frozen=True)
class CustomerScope:
    """Whose orders a tool may read. Built from graph state, never from the model's output."""

    tenant_id: UUID
    customer_id: UUID


INJECTED_KEYS = frozenset({"tenant_id", "customer_id"})
# The same text for a missing order, another customer's order and another tenant's order, so a
# customer cannot tell the cases apart (R8).
NOT_FOUND = "I couldn't find an order with that number on your account."
