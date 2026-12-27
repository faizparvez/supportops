"""The order tools' schemas and the customer scope (spec 06, R7, R8).

Two kinds of values never mix. The model fills in `LookupOrderArgs` and `ListOrdersArgs`: only
business arguments, nothing that says whose data to read. Who the customer is comes from
`CustomerScope`, built from the checkpointed state in code. If a model passes `tenant_id` or
`customer_id` anyway, the executor drops them (`INJECTED_KEYS`), so a prompt injection cannot
widen what a tool reads.

`run_tool` is the one function the graph's tool executor calls: it strips the injected keys,
validates, runs, writes one `tool_calls` row and emits one `tool_call` event.
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine

from supportops.chat.events import ChatEvent, ToolCallEvent, ToolName
from supportops.db.models import Order
from supportops.db.repositories import orders as order_repo
from supportops.db.repositories import tool_calls
from supportops.db.session import tenant_session
from supportops.graph.context import TurnContext

logger = logging.getLogger(__name__)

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
TOOL_FAILED = "I couldn't look that up just now. Please try again in a moment."
INVALID_ARGUMENTS = "I couldn't use those details. Please check the order number and try again."
UNKNOWN_TOOL = "That isn't something I can do."


@dataclass(frozen=True)
class ToolResult:
    """What a tool hands back: the text the model reads, a short audit line, and the outcome."""

    content: str
    summary: str
    status: Literal["ok", "error"] = "ok"


def money(cents: int, currency: str) -> str:
    """Prices are stored as integer cents; the model and the customer read 49.90 USD."""
    return f"{cents // 100}.{cents % 100:02d} {currency}"


def describe_order(order: Order) -> str:
    """One order as plain text for the model: number, status, dates, total and item lines."""
    lines = [
        f"Order {order.order_number}: {order.status}, placed {order.placed_at:%Y-%m-%d}"
        + (f", delivered {order.delivered_at:%Y-%m-%d}" if order.delivered_at else "")
        + f", total {money(order.total_cents, order.currency)}."
    ]
    for item in order.items:
        size = f", size {item.size}" if item.size else ""
        sale = ", final sale" if item.final_sale else ""
        price = money(item.price_cents, order.currency)
        lines.append(f"- {item.qty} x {item.name}{size} ({price} each{sale})")
    return "\n".join(lines)


async def lookup_order(
    engine: AsyncEngine, scope: CustomerScope, args: LookupOrderArgs
) -> ToolResult:
    """One of the signed-in customer's orders, or the same NOT_FOUND for any other case (R8)."""
    async with tenant_session(engine, scope.tenant_id) as session:
        order = await order_repo.get_order_by_number(
            session, scope.tenant_id, scope.customer_id, args.order_number
        )
    if order is None:
        return ToolResult(NOT_FOUND, "not found")
    return ToolResult(describe_order(order), f"found {order.order_number} ({order.status})")


async def list_orders(
    engine: AsyncEngine, scope: CustomerScope, args: ListOrdersArgs
) -> ToolResult:
    """The signed-in customer's recent orders, newest first, optionally one status."""
    async with tenant_session(engine, scope.tenant_id) as session:
        orders = await order_repo.list_orders(
            session, scope.tenant_id, scope.customer_id, status=args.status, limit=args.limit
        )
    if not orders:
        return ToolResult(
            "You have no orders" + (f" with status {args.status}." if args.status else "."),
            "0 orders",
        )
    return ToolResult("\n".join(describe_order(order) for order in orders), f"{len(orders)} orders")


# Name -> (argument model, function). Code, not the model, decides what a name can run.
TOOLS: dict[str, tuple[type[BaseModel], Callable[..., Any]]] = {
    "lookup_order": (LookupOrderArgs, lookup_order),
    "list_orders": (ListOrdersArgs, list_orders),
}


async def run_tool(
    name: str,
    raw_args: dict[str, Any],
    scope: CustomerScope,
    context: TurnContext,
    conversation_id: UUID,
    *,
    emit: Callable[[ChatEvent], None],
) -> str:
    """Run one tool call the model asked for, and return the text for its ToolMessage.

    Why it exists: the model's arguments are untrusted. `tenant_id` and `customer_id` are
    dropped before validation (and noted in the log), the scope comes from `scope`, a tool that
    fails logs only its exception class, and every call leaves one `tool_calls` row and one
    `tool_call` event with no arguments in it.
    """
    if name not in TOOLS:
        return UNKNOWN_TOOL  # not a ToolName, so there is nothing to log
    schema, function = TOOLS[name]
    dropped = sorted(INJECTED_KEYS & raw_args.keys())
    cleaned = {key: value for key, value in raw_args.items() if key not in INJECTED_KEYS}
    started = time.perf_counter()
    logged_args = cleaned
    try:
        args = schema.model_validate(cleaned)
        logged_args = args.model_dump(mode="json")
        result = cast("ToolResult", await function(context.engine, scope, args))
    except ValidationError:
        result = ToolResult(INVALID_ARGUMENTS, "invalid arguments", "error")
    except Exception as error:
        logger.warning("Tool %s failed", name, exc_info=True)
        result = ToolResult(TOOL_FAILED, type(error).__name__, "error")
    summary = result.summary
    if dropped:
        summary = f"{summary}; ignored injected keys: {', '.join(dropped)}"
    async with tenant_session(context.engine, scope.tenant_id) as session:
        await tool_calls.record_tool_call(
            session,
            scope.tenant_id,
            conversation_id=conversation_id,
            tool_name=name,
            args=logged_args,
            result_summary=summary[:500],
            status=result.status,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
    emit(ToolCallEvent(name=cast("ToolName", name), status=result.status))
    return result.content
