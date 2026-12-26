"""The refund policy and the fixed refund messages (spec 06, R17, R18, R21; AC12, AC13, AC34).

Pure code, no database: a frozen `now` and plain dataclasses make every rule's boundary testable.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from supportops.refunds import templates
from supportops.refunds.policy import (
    REFUND_WINDOW,
    ItemFacts,
    OpenRefund,
    OrderFacts,
    check_refund_policy,
)

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
CONVERSATION = uuid4()
OTHER_CONVERSATION = uuid4()


def make_order(
    *,
    status: str = "delivered",
    days_ago: float | None = 5,
    total_cents: int = 15000,
) -> OrderFacts:
    delivered = None if days_ago is None else NOW - timedelta(days=days_ago)
    return OrderFacts(
        id=uuid4(),
        order_number="VO-10023",
        status=status,
        delivered_at=delivered,
        total_cents=total_cents,
        currency="USD",
    )


def make_item(sku: str = "SKU-1", *, qty: int = 1, price: int = 10000, final: bool = False):
    return ItemFacts(sku=sku, name=f"Item {sku}", qty=qty, price_cents=price, final_sale=final)


DEFAULT_ITEMS = [make_item("SKU-1", qty=1, price=10000), make_item("SKU-2", qty=2, price=2500)]


def check(order=None, items=None, open_refunds=(), now=NOW):
    return check_refund_policy(
        order or make_order(),
        DEFAULT_ITEMS if items is None else items,
        now,
        open_refunds=open_refunds,
        conversation_id=CONVERSATION,
    )


def passed(result) -> list[bool]:
    return [rule.passed for rule in result.rules]


def open_refund(status: str, conversation=OTHER_CONVERSATION) -> OpenRefund:
    return OpenRefund(id=uuid4(), conversation_id=conversation, status=status)


def test_a_delivered_recent_order_passes_all_five_rules():
    result = check()
    assert result.eligible
    assert passed(result) == [True] * 5
    assert [rule.rule for rule in result.rules] == [1, 2, 3, 4, 5]


def test_amount_is_price_times_quantity_of_the_items():
    assert check().amount_cents == 10000 + 2 * 2500


def test_rule_1_fails_unless_the_order_is_delivered():
    for status in ("processing", "shipped", "cancelled", "returned"):
        result = check(make_order(status=status))
        assert not result.eligible
        assert not result.rules[0].passed, status


def test_rule_2_day_30_passes_and_day_31_fails():
    assert timedelta(days=30) == REFUND_WINDOW
    assert check(make_order(days_ago=30)).rules[1].passed
    day_31 = check(make_order(days_ago=31))
    assert not day_31.rules[1].passed
    assert not day_31.eligible


def test_rule_2_fails_when_there_is_no_delivery_date():
    assert not check(make_order(days_ago=None)).rules[1].passed


def test_rule_3_fails_when_every_item_is_final_sale():
    items = [make_item("A", final=True), make_item("B", final=True)]
    result = check(items=items)
    assert not result.eligible
    assert not result.rules[2].passed
    assert result.amount_cents == 0


def test_rule_3_passes_for_a_mixed_order_and_refunds_only_regular_items():
    items = [
        make_item("REG", qty=2, price=3000),
        make_item("FINAL-1", qty=1, price=5000, final=True),
        make_item("FINAL-2", qty=3, price=1000, final=True),
    ]
    result = check(make_order(total_cents=14000), items)
    assert result.eligible
    assert result.rules[2].passed
    assert result.amount_cents == 6000
    assert result.excluded_items == ("FINAL-1", "FINAL-2")


def test_rule_4_amount_equal_to_the_total_passes_and_above_it_fails():
    items = [make_item("A", qty=1, price=15000)]
    assert check(make_order(total_cents=15000), items).rules[3].passed
    over = check(make_order(total_cents=14999), items)
    assert not over.rules[3].passed
    assert not over.eligible


def test_rule_5_passes_with_no_open_refund():
    assert check(open_refunds=[]).rules[4].passed


def test_rule_5_passes_for_this_conversations_own_requested_refund_replay():
    result = check(open_refunds=[open_refund("requested", CONVERSATION)])
    assert result.rules[4].passed
    assert result.eligible


def test_rule_5_fails_for_another_conversations_open_refund_in_any_state():
    for status in ("requested", "approved", "executed"):
        result = check(open_refunds=[open_refund(status, OTHER_CONVERSATION)])
        assert not result.rules[4].passed, status
        assert not result.eligible


def test_rule_5_fails_for_this_conversations_approved_or_executed_refund():
    for status in ("approved", "executed"):
        result = check(open_refunds=[open_refund(status, CONVERSATION)])
        assert not result.rules[4].passed, status


def test_rule_5_fails_if_any_one_of_several_open_refunds_is_not_a_replay():
    refunds = [open_refund("requested", CONVERSATION), open_refund("executed", OTHER_CONVERSATION)]
    assert not check(open_refunds=refunds).rules[4].passed


def test_as_json_lists_all_five_rules_in_order():
    data = check(make_order(status="shipped")).as_json()
    assert data["eligible"] is False
    assert [rule["rule"] for rule in data["rules"]] == [1, 2, 3, 4, 5]
    assert set(data["rules"][0]) == {"rule", "name", "passed", "detail"}
    assert data["rules"][0]["passed"] is False
    assert data["amount_cents"] == 15000
    assert data["excluded_items"] == []


# --- fixed templates ---------------------------------------------------------------------------


def test_money_formats_dollars_and_other_currencies():
    assert templates.money(0, "USD") == "$0.00"
    assert templates.money(12345, "USD") == "$123.45"
    assert templates.money(5, "USD") == "$0.05"
    assert templates.money(1999, "EUR") == "19.99 EUR"


def test_awaiting_review_template():
    assert templates.awaiting_review(make_order(), 12500) == (
        "I've sent your refund request for order VO-10023 ($125.00) to our team for review. "
        "I'll let you know here as soon as there is a decision."
    )


def test_approved_template():
    assert templates.approved(make_order(), 12500) == (
        "Good news: your refund of $125.00 for order VO-10023 was approved. "
        "It has been issued (this is a demo, so no real money moved)."
    )


def test_rejected_template_includes_the_admins_reason():
    assert templates.rejected(make_order(), "Item was worn") == (
        "Your refund request for order VO-10023 was not approved. Reason: Item was worn"
    )


def test_ineligible_template_names_every_failed_rule():
    result = check(make_order(status="shipped", days_ago=40))
    failed = [rule for rule in result.rules if not rule.passed]
    text = templates.ineligible(make_order(status="shipped", days_ago=40), failed)
    assert text.startswith("I can't refund order VO-10023 because:")
    for rule in failed:
        assert f"- {rule.detail}" in text


def test_not_found_template():
    assert templates.not_found() == (
        "I couldn't find an order with that number on your account. "
        "Please check the number and try again."
    )


def test_already_refunded_template():
    assert templates.already_refunded(make_order()) == (
        "Order VO-10023 already has a refund request, so I can't start another one."
    )


def test_ask_for_template_for_each_missing_field():
    assert templates.ask_for(["order_number"]) == (
        "Which order would you like a refund for? Please send the order number, like VO-10001."
    )
    assert templates.ask_for(["reason"]) == "What is the reason for the refund?"
    assert templates.ask_for(["order_number", "reason"]) == (
        "Which order would you like a refund for, and why? "
        "Please send the order number, like VO-10001, and a short reason."
    )
