"""Fixed customer-facing refund messages (spec 06, R21, R27).

No LLM writes these: the text of every refund outcome is code, so a model can't promise
money or reword a decision.
"""

from collections.abc import Sequence

from supportops.refunds.policy import OrderFacts, RuleResult


def money(cents: int, currency: str) -> str:
    """Format cents as `$12.34` for USD or `12.34 EUR` for any other currency."""
    amount = f"{cents // 100}.{cents % 100:02d}"
    return f"${amount}" if currency == "USD" else f"{amount} {currency}"


def awaiting_review(order: OrderFacts, amount_cents: int) -> str:
    return (
        f"I've sent your refund request for order {order.order_number} "
        f"({money(amount_cents, order.currency)}) to our team for review. "
        "I'll let you know here as soon as there is a decision."
    )


def approved(order: OrderFacts, amount_cents: int) -> str:
    return (
        f"Good news: your refund of {money(amount_cents, order.currency)} for order "
        f"{order.order_number} was approved. "
        "It has been issued (this is a demo, so no real money moved)."
    )


def rejected(order: OrderFacts, reason: str) -> str:
    return f"Your refund request for order {order.order_number} was not approved. Reason: {reason}"


def ineligible(order: OrderFacts, failed_rules: Sequence[RuleResult]) -> str:
    lines = "\n".join(f"- {rule.detail}" for rule in failed_rules)
    return f"I can't refund order {order.order_number} because:\n{lines}"


def not_found() -> str:
    return (
        "I couldn't find an order with that number on your account. "
        "Please check the number and try again."
    )


def already_refunded(order: OrderFacts) -> str:
    return f"Order {order.order_number} already has a refund request, so I can't start another one."


def ask_for(missing: Sequence[str]) -> str:
    """Ask for whatever the customer has not yet given: `order_number`, `reason`, or both."""
    if "order_number" in missing and "reason" in missing:
        return (
            "Which order would you like a refund for, and why? "
            "Please send the order number, like VO-10001, and a short reason."
        )
    if "order_number" in missing:
        return (
            "Which order would you like a refund for? Please send the order number, like VO-10001."
        )
    return "What is the reason for the refund?"
