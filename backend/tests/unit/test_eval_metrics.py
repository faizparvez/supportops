"""Eval metrics on tiny hand-made cases (AC13, AC25 picker, eval plan §2.1, §2.2)."""

from dataclasses import dataclass
from uuid import UUID

import pytest

from eval.dataset import GoldSnippet, ToolStep
from eval.metrics import (
    AbstentionScores,
    ApprovalCase,
    SweepRow,
    ThresholdGap,
    abstention_scores,
    approval_correctness,
    first_hit_rank,
    intent_accuracy,
    is_hit,
    mrr,
    normalize,
    pick_threshold,
    recall_at_k,
    span_coverage,
    sweep,
    threshold_gap,
    trajectory_match,
)

DOC_A, DOC_B = UUID(int=100), UUID(int=200)


@dataclass(frozen=True)
class Chunk:
    chunk_id: UUID
    document_id: UUID
    text: str
    ordinal: int


def chunk(n: int, text: str, *, document: UUID = DOC_A, ordinal: int | None = None) -> Chunk:
    return Chunk(UUID(int=n), document, text, n if ordinal is None else ordinal)


def doc_ids(*chunks: Chunk) -> dict[UUID, str]:
    return {c.chunk_id: ("returns" if c.document_id == DOC_A else "shipping") for c in chunks}


def test_normalize_lowercases_strips_punctuation_and_collapses_whitespace() -> None:
    assert normalize("  Final-sale items CAN'T\n be   refunded. ") == [
        "final",
        "sale",
        "items",
        "can",
        "t",
        "be",
        "refunded",
    ]


def test_span_coverage_is_the_snippets_range_of_the_longest_common_span() -> None:
    assert span_coverage("we ship in 3 to 5 days", "ship in 3 to 5 business days") == (0, 5)
    assert span_coverage("nothing shared", "ship in 3 days") is None


def test_is_hit_needs_the_right_document_and_80_percent_overlap() -> None:
    snippet = "one two three four five six seven eight nine ten"
    good = chunk(1, "x one two three four five six seven eight y")  # 8 of 10
    short = chunk(2, "one two three four five six seven")  # 7 of 10
    other_doc = chunk(3, snippet, document=DOC_B)
    ids = doc_ids(good, short, other_doc)

    assert is_hit(good, "returns", snippet, ids)
    assert not is_hit(short, "returns", snippet, ids)
    assert not is_hit(other_doc, "returns", snippet, ids)


def test_first_hit_rank_single_chunk() -> None:
    gold = [GoldSnippet("returns", "refunds within 30 days")]
    chunks = [chunk(1, "shipping is free"), chunk(2, "Refunds within 30 days of delivery")]

    assert first_hit_rank(chunks, gold, doc_ids(*chunks)) == 2


def test_first_hit_rank_none_when_missed() -> None:
    gold = [GoldSnippet("returns", "refunds within 30 days")]
    chunks = [chunk(1, "shipping is free")]

    assert first_hit_rank(chunks, gold, doc_ids(*chunks)) is None


def test_a_snippet_split_across_adjacent_chunks_counts_at_the_later_rank() -> None:
    snippet = "one two three four five six seven eight nine ten"
    first = chunk(1, "intro one two three four five", ordinal=4)
    second = chunk(2, "unrelated text", ordinal=9)
    third = chunk(3, "five six seven eight nine ten outro", ordinal=5)
    chunks = [first, second, third]

    assert first_hit_rank(chunks, [GoldSnippet("returns", snippet)], doc_ids(*chunks)) == 3


def test_split_halves_that_are_not_adjacent_do_not_count() -> None:
    snippet = "one two three four five six seven eight nine ten"
    chunks = [
        chunk(1, "one two three four five", ordinal=1),
        chunk(2, "six seven eight nine ten", ordinal=3),
    ]

    assert first_hit_rank(chunks, [GoldSnippet("returns", snippet)], doc_ids(*chunks)) is None


def test_split_halves_must_cover_the_whole_snippet() -> None:
    snippet = "one two three four five six seven eight nine ten"
    chunks = [
        chunk(1, "one two three four", ordinal=1),
        chunk(2, "six seven eight nine ten", ordinal=2),
    ]

    assert first_hit_rank(chunks, [GoldSnippet("returns", snippet)], doc_ids(*chunks)) is None


def test_several_gold_snippets_need_all_hit_at_the_last_ones_rank() -> None:
    gold = [GoldSnippet("returns", "refunds in 30 days"), GoldSnippet("shipping", "free over 75")]
    chunks = [
        chunk(1, "refunds in 30 days"),
        chunk(2, "nope"),
        chunk(3, "free over 75", document=DOC_B),
    ]

    assert first_hit_rank(chunks, gold, doc_ids(*chunks)) == 3
    assert first_hit_rank(chunks[:2], gold, doc_ids(*chunks)) is None


def test_recall_at_k_and_mrr() -> None:
    ranks = [1, 3, None, 6]

    assert recall_at_k(ranks, 5) == pytest.approx(2 / 4)
    assert mrr(ranks) == pytest.approx((1 + 1 / 3 + 0 + 1 / 6) / 4)
    assert recall_at_k([], 5) == 0.0
    assert mrr([]) == 0.0


def test_abstention_scores() -> None:
    # (answerable, abstained)
    rows = [
        (False, True),
        (False, True),
        (False, False),
        (True, True),
        (True, False),
        (True, False),
    ]

    assert abstention_scores(rows) == AbstentionScores(
        recall=2 / 3, precision=2 / 3, false_rate=1 / 3, n_answerable=3, n_unanswerable=3
    )


def test_abstention_precision_is_zero_without_abstentions() -> None:
    assert abstention_scores([(True, False), (False, False)]).precision == 0.0


def test_sweep_has_one_row_per_distinct_score() -> None:
    # (answerable, top score); None means no chunks, which always abstains.
    rows = sweep([(True, 5.0), (True, 2.0), (False, 1.0), (False, 2.0), (False, None)])

    assert [row.threshold for row in rows] == [1.0, 2.0, 5.0]
    assert rows[0] == SweepRow(threshold=1.0, recall=1 / 3, false_rate=0.0)
    assert rows[1] == SweepRow(threshold=2.0, recall=2 / 3, false_rate=0.0)
    assert rows[2] == SweepRow(threshold=5.0, recall=1.0, false_rate=0.5)


def test_pick_threshold_is_the_midpoint_below_the_first_row_with_the_best_allowed_recall() -> None:
    rows = [
        SweepRow(threshold=-8.0, recall=0.5, false_rate=0.0),
        SweepRow(threshold=-6.0, recall=0.8, false_rate=0.0),
        SweepRow(threshold=-2.0, recall=1.0, false_rate=0.0),
        SweepRow(threshold=3.0, recall=1.0, false_rate=0.08),  # same recall, more refusals
        SweepRow(threshold=4.0, recall=1.0, false_rate=0.2),
    ]

    assert pick_threshold(rows) == -4.0


def test_pick_threshold_respects_the_false_abstention_limit() -> None:
    rows = [
        SweepRow(threshold=-3.0, recall=0.2, false_rate=0.0),
        SweepRow(threshold=-1.0, recall=0.6, false_rate=0.10),
        SweepRow(threshold=0.5, recall=0.9, false_rate=0.11),
    ]

    assert pick_threshold(rows) == -2.0
    assert pick_threshold(rows, max_false_rate=0.2) == pytest.approx(-0.25)


def test_pick_threshold_with_no_lower_score_keeps_the_first_threshold() -> None:
    assert pick_threshold([SweepRow(threshold=1.5, recall=0.4, false_rate=0.0)]) == 1.5


def test_pick_threshold_refuses_when_no_row_fits() -> None:
    with pytest.raises(ValueError):
        pick_threshold([SweepRow(threshold=1.0, recall=1.0, false_rate=0.5)])
    with pytest.raises(ValueError):
        pick_threshold([])


def test_threshold_gap_records_the_edges_the_midpoint_rule_uses() -> None:
    rows = [
        SweepRow(threshold=-8.0, recall=0.5, false_rate=0.0),
        SweepRow(threshold=-6.0, recall=0.8, false_rate=0.0),
        SweepRow(threshold=-2.0, recall=1.0, false_rate=0.05),
        SweepRow(threshold=3.0, recall=1.0, false_rate=0.2),
    ]

    gap = threshold_gap(rows)

    # Hardest unanswerable question scored -6.0; lowest answerable above it scored -2.0.
    assert gap == ThresholdGap(low=-6.0, high=-2.0, recall=1.0, false_rate=0.05)
    assert pick_threshold(rows) == (gap.low + gap.high) / 2


def test_threshold_gap_has_no_lower_edge_when_the_first_row_already_wins() -> None:
    gap = threshold_gap([SweepRow(threshold=1.5, recall=0.4, false_rate=0.0)])

    assert (gap.low, gap.high) == (None, 1.5)


# ---- action scenarios (R37, AC25)


def test_intent_accuracy_is_the_share_of_matching_intents() -> None:
    pairs = [("refund", "refund"), ("human", "complaint"), ("other", "other"), ("refund", None)]

    assert intent_accuracy(pairs) == 0.5


def steps(*pairs: tuple[str, str]) -> list[ToolStep]:
    return [ToolStep(name, status) for name, status in pairs]


def test_trajectory_match_needs_the_same_tools_in_the_same_order_and_status() -> None:
    ok = steps(("request_refund", "ok"), ("execute_mock_refund", "ok"))
    cases = [
        (ok, ok),  # equal
        (ok, list(reversed(ok))),  # wrong order
        (ok, ok[:1]),  # a step missing
        (steps(("request_refund", "refused")), steps(("request_refund", "ok"))),  # wrong status
        ([], []),  # no tools expected and none used
    ]

    assert trajectory_match(cases) == 2 / 5


POLICY = {"eligible": False, "failed_rules": [2]}
FINAL = {
    "refund_status": "executed",
    "approval_status": "approved",
    "conversation_status": "active",
}


def test_approval_correctness_needs_the_policy_and_every_final_state_right() -> None:
    cases = [
        ApprovalCase(POLICY, POLICY, FINAL, dict(FINAL)),  # right
        ApprovalCase(POLICY, {"eligible": False, "failed_rules": [1]}, FINAL, FINAL),  # rule
        ApprovalCase(POLICY, POLICY, FINAL, {**FINAL, "refund_status": "approved"}),  # money state
        ApprovalCase(None, None, FINAL, FINAL),  # no policy applies, and none ran
        ApprovalCase(None, POLICY, FINAL, FINAL),  # a policy ran that should not have
    ]

    assert approval_correctness(cases) == 2 / 5


@pytest.mark.parametrize("metric", [intent_accuracy, trajectory_match, approval_correctness])
def test_the_action_metrics_refuse_an_empty_run(metric: object) -> None:
    with pytest.raises(ValueError, match="no scenarios"):
        metric([])  # type: ignore[operator]
