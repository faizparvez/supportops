"""`clean_draft`: what the refund path keeps from the model's extraction (spec 06, R20, Q3)."""

from supportops.graph.nodes.refund import MAX_REASON_CHARS, RefundDetails, clean_draft
from supportops.graph.state import RefundDraft


def test_the_order_number_is_uppercased_and_trimmed() -> None:
    draft = clean_draft(RefundDetails(order_number="  vo-10002 ", reason="too small"), None)

    assert draft["order_number"] == "VO-10002"


def test_a_mixed_case_number_matches_the_stored_form() -> None:
    assert clean_draft(RefundDetails(order_number="Vo-10023"), None)["order_number"] == "VO-10023"


def test_an_empty_field_keeps_the_earlier_value() -> None:
    previous = RefundDraft(order_number="VO-10002", reason=None)

    draft = clean_draft(RefundDetails(order_number=None, reason="too small"), previous)

    assert draft == {"order_number": "VO-10002", "reason": "too small"}


def test_the_reason_is_cut_to_500_characters() -> None:
    draft = clean_draft(RefundDetails(order_number="VO-1", reason="x" * 700), None)

    assert draft["reason"] is not None and len(draft["reason"]) == MAX_REASON_CHARS


def test_nothing_given_and_nothing_before_is_all_missing() -> None:
    assert clean_draft(RefundDetails(), None) == {"order_number": None, "reason": None}
