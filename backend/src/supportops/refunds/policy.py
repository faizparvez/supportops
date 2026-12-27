"""The refund policy: five rules in plain Python (spec 06, R17, R18).

Pure on purpose: no I/O and an injected `now`, so every rule's boundary is a unit test, and
the model never decides eligibility or the amount. The amount comes from `order_items`.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

REFUND_WINDOW = timedelta(days=30)


@dataclass(frozen=True)
class OrderFacts:
    id: UUID
    order_number: str
    status: str
    delivered_at: datetime | None
    total_cents: int
    currency: str


@dataclass(frozen=True)
class ItemFacts:
    sku: str
    name: str
    qty: int
    price_cents: int
    final_sale: bool


@dataclass(frozen=True)
class OpenRefund:
    """A refund of the order that is still alive (rejected ones are not open)."""

    id: UUID
    conversation_id: UUID
    status: Literal["requested", "approved", "executed"]


@dataclass(frozen=True)
class RuleResult:
    rule: int
    name: str
    passed: bool
    detail: str


@dataclass(frozen=True)
class PolicyResult:
    eligible: bool
    rules: tuple[RuleResult, ...]  # always 5, in order
    amount_cents: int  # sum(price_cents * qty) of the non-final-sale items
    excluded_items: tuple[str, ...]  # final-sale SKUs left out of a mixed order

    def as_json(self) -> dict[str, Any]:
        """The shape stored in `approvals.policy_result` and shown in the admin queue."""
        return {
            "eligible": self.eligible,
            "amount_cents": self.amount_cents,
            "excluded_items": list(self.excluded_items),
            "rules": [
                {"rule": r.rule, "name": r.name, "passed": r.passed, "detail": r.detail}
                for r in self.rules
            ],
        }


def check_refund_policy(
    order: OrderFacts,
    items: Sequence[ItemFacts],
    now: datetime,
    *,
    open_refunds: Sequence[OpenRefund],
    conversation_id: UUID,
) -> PolicyResult:
    """Check all five rules and compute the refundable amount.

    Rule 5 passes if no open refund exists, or the only ones are THIS conversation's
    `requested` refund (a replay of a turn that died). An approved or executed refund of
    this same conversation still fails it.
    """
    regular = [item for item in items if not item.final_sale]
    excluded = tuple(item.sku for item in items if item.final_sale) if regular else ()
    amount = sum(item.price_cents * item.qty for item in regular)

    delivered = order.status == "delivered"
    if order.delivered_at is None:
        in_window = False
        window_detail = "the order has no delivery date, so the 30-day window can't be checked"
    else:
        in_window = now - order.delivered_at <= REFUND_WINDOW
        window_detail = (
            "the order was delivered within the last 30 days"
            if in_window
            else "the order was delivered more than 30 days ago"
        )
    blocking = [
        refund
        for refund in open_refunds
        if not (refund.conversation_id == conversation_id and refund.status == "requested")
    ]

    rules = (
        RuleResult(
            1,
            "order_delivered",
            delivered,
            "the order has been delivered"
            if delivered
            else f"the order is {order.status}, and only delivered orders can be refunded",
        ),
        RuleResult(2, "within_window", in_window, window_detail),
        RuleResult(
            3,
            "refundable_items",
            bool(regular),
            "the order has items that can be refunded"
            if regular
            else "every item in the order is final sale",
        ),
        RuleResult(
            4,
            "amount_within_total",
            amount <= order.total_cents,
            "the refund is not more than the order total"
            if amount <= order.total_cents
            else "the refund would be more than the order total",
        ),
        RuleResult(
            5,
            "no_open_refund",
            not blocking,
            "no other refund is open for this order"
            if not blocking
            else "the order already has a refund request",
        ),
    )
    return PolicyResult(
        eligible=all(rule.passed for rule in rules),
        rules=rules,
        amount_cents=amount,
        excluded_items=excluded,
    )
