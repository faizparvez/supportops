"""Retrieval and abstention metrics (eval plan §2.1, §2.2). Pure functions, no I/O.

Gold labels are a document key plus a snippet, not chunk IDs, so the labels survive
re-chunking: a chunk is a hit if it is from the right document and covers the snippet.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from eval.dataset import GoldSnippet, ToolStep

# A chunk is a hit when its longest common span with the snippet covers this share of it.
HIT_OVERLAP = 0.8
# Floating-point slack, so 8 of 10 tokens counts as 0.8.
EPSILON = 1e-9


class ChunkLike(Protocol):
    """What the metrics read from a retrieved chunk."""

    @property
    def chunk_id(self) -> UUID: ...
    @property
    def document_id(self) -> UUID: ...
    @property
    def text(self) -> str: ...
    @property
    def ordinal(self) -> int: ...


def normalize(text: str) -> list[str]:
    """Lowercase, strip punctuation, split on whitespace."""
    return re.sub(r"[^\w\s]", " ", text.lower()).split()


def span_coverage(chunk: str, snippet: str) -> tuple[int, int] | None:
    """The snippet token range [start, end) of the longest span shared with the chunk.

    Classic longest-common-substring dynamic programming over tokens. None if nothing shared.
    """
    a, b = normalize(chunk), normalize(snippet)
    best_length, best_end = 0, 0
    previous = [0] * (len(b) + 1)
    for token in a:
        current = [0] * (len(b) + 1)
        for j, other in enumerate(b, start=1):
            if token == other:
                current[j] = previous[j - 1] + 1
                if current[j] > best_length:
                    best_length, best_end = current[j], j
        previous = current
    if best_length == 0:
        return None
    return best_end - best_length, best_end


def _covered_range(
    chunk: ChunkLike, gold: GoldSnippet, doc_ids: Mapping[UUID, str]
) -> tuple[int, int] | None:
    if doc_ids.get(chunk.chunk_id) != gold.doc_id:
        return None
    return span_coverage(chunk.text, gold.snippet)


def is_hit(chunk: ChunkLike, doc_id: str, snippet: str, doc_ids: Mapping[UUID, str]) -> bool:
    """True if the chunk is from `doc_id` and covers at least 80% of the snippet."""
    covered = _covered_range(chunk, GoldSnippet(doc_id, snippet), doc_ids)
    if covered is None:
        return False
    return (covered[1] - covered[0]) / len(normalize(snippet)) >= HIT_OVERLAP - EPSILON


def _snippet_rank(
    chunks: Sequence[ChunkLike], gold: GoldSnippet, doc_ids: Mapping[UUID, str]
) -> int | None:
    """Best rank (from 1) at which one snippet is found, by one chunk or two adjacent ones."""
    length = len(normalize(gold.snippet))
    ranges = [_covered_range(chunk, gold, doc_ids) for chunk in chunks]
    candidates = [
        rank
        for rank, chunk in enumerate(chunks, start=1)
        if is_hit(chunk, gold.doc_id, gold.snippet, doc_ids)
    ]
    # A snippet split by the chunker: two chunks of the same document with consecutive
    # ordinals whose ranges together cover it fully, counted at the later rank.
    for i, (first, first_range) in enumerate(zip(chunks, ranges, strict=True)):
        for j in range(i + 1, len(chunks)):
            second, second_range = chunks[j], ranges[j]
            if first_range is None or second_range is None:
                continue
            if first.document_id != second.document_id:
                continue
            if abs(first.ordinal - second.ordinal) != 1:
                continue
            (s1, e1), (s2, e2) = sorted((first_range, second_range))
            if s1 == 0 and e2 == length and e1 >= s2:
                candidates.append(j + 1)
    return min(candidates, default=None)


def first_hit_rank(
    chunks: Sequence[ChunkLike], gold: Sequence[GoldSnippet], doc_ids: Mapping[UUID, str]
) -> int | None:
    """The rank at which every gold snippet has been found, or None if one never is."""
    ranks = [_snippet_rank(chunks, snippet, doc_ids) for snippet in gold]
    if not ranks or any(rank is None for rank in ranks):
        return None
    return max(rank for rank in ranks if rank is not None)


def recall_at_k(ranks: Sequence[int | None], k: int) -> float:
    """Share of questions whose answer was found in the top k."""
    if not ranks:
        return 0.0
    return sum(1 for rank in ranks if rank is not None and rank <= k) / len(ranks)


def mrr(ranks: Sequence[int | None]) -> float:
    """Mean reciprocal rank: 1 for a hit at rank 1, 1/2 at rank 2, 0 for a miss."""
    if not ranks:
        return 0.0
    return sum(1 / rank for rank in ranks if rank is not None) / len(ranks)


@dataclass(frozen=True)
class AbstentionScores:
    """How well "I don't know" was used. Precision is 0.0 when nothing abstained."""

    recall: float
    precision: float
    false_rate: float
    n_answerable: int
    n_unanswerable: int


def abstention_scores(rows: Sequence[tuple[bool, bool]]) -> AbstentionScores:
    """From (answerable, abstained) pairs: recall on unanswerable questions, precision of
    abstaining, and the false-abstention rate on answerable ones."""
    answerable = [abstained for is_answerable, abstained in rows if is_answerable]
    unanswerable = [abstained for is_answerable, abstained in rows if not is_answerable]
    correct, wrong = sum(unanswerable), sum(answerable)
    return AbstentionScores(
        recall=correct / len(unanswerable) if unanswerable else 0.0,
        precision=correct / (correct + wrong) if correct + wrong else 0.0,
        false_rate=wrong / len(answerable) if answerable else 0.0,
        n_answerable=len(answerable),
        n_unanswerable=len(unanswerable),
    )


@dataclass(frozen=True)
class SweepRow:
    """Abstaining whenever the top score is below `threshold` would give these rates."""

    threshold: float
    recall: float
    false_rate: float


def sweep(top_scores: Sequence[tuple[bool, float | None]]) -> list[SweepRow]:
    """One row per distinct observed top score. A None score (no chunks) always abstains."""
    thresholds = sorted({score for _, score in top_scores if score is not None})
    rows = []
    for threshold in thresholds:
        decisions = [
            (answerable, score is None or score < threshold) for answerable, score in top_scores
        ]
        scores = abstention_scores(decisions)
        rows.append(SweepRow(threshold, scores.recall, scores.false_rate))
    return rows


@dataclass(frozen=True)
class ThresholdGap:
    """The scores the abstain threshold must fall between, and what any value inside decides.

    `low` is the highest unanswerable top score the threshold can still catch within the
    false-abstention limit (None if no lower score exists). With the reranker that is the
    hardest unanswerable question; with cosine a near-miss question can score higher and stay
    uncaught. `high` is the lowest answerable top score above `low`. Abstaining means
    score < threshold, so every threshold in (low, high] makes the same decisions on the
    golden set.
    """

    low: float | None
    high: float
    recall: float
    false_rate: float


def threshold_gap(rows: Sequence[SweepRow], max_false_rate: float = 0.10) -> ThresholdGap:
    """Find the gap the abstain threshold belongs in (R33, revised 2026-12-21).

    1. The best abstention recall whose false-abstention rate is at most `max_false_rate`.
    2. The lowest threshold that reaches it: higher ones only refuse more answerable questions.
    3. The gap from the next lower observed score up to that threshold.
    """
    ordered = sorted(rows, key=lambda row: row.threshold)
    allowed = [row for row in ordered if row.false_rate <= max_false_rate + EPSILON]
    if not allowed:
        raise ValueError("no threshold keeps the false-abstention rate within the limit")
    best = max(row.recall for row in allowed)
    first = next(row for row in allowed if row.recall >= best - EPSILON)
    index = ordered.index(first)
    low = ordered[index - 1].threshold if index > 0 else None
    return ThresholdGap(
        low=low, high=first.threshold, recall=first.recall, false_rate=first.false_rate
    )


def pick_threshold(rows: Sequence[SweepRow], max_false_rate: float = 0.10) -> float:
    """Choose an abstain threshold: the midpoint of `threshold_gap`. Every threshold in the gap
    makes the same decisions on the golden set, and the middle leaves a margin on both sides
    for questions it hasn't seen. With no lower score, the gap's upper edge itself.
    """
    gap = threshold_gap(rows, max_false_rate)
    return gap.high if gap.low is None else (gap.low + gap.high) / 2


# ---- action scenarios (spec 06, R37)


@dataclass(frozen=True)
class ApprovalCase:
    """What a scenario expected of the refund policy and the final states, and what happened."""

    expected_policy: dict[str, object] | None
    observed_policy: dict[str, object] | None
    expected_final: dict[str, str | None]
    observed_final: dict[str, str | None]


def _share(hits: Sequence[bool]) -> float:
    if not hits:
        raise ValueError("no scenarios to score")
    return sum(hits) / len(hits)


def intent_accuracy(pairs: Sequence[tuple[str, str | None]]) -> float:
    """Share of scenarios whose final routed intent equals the expected one."""
    return _share([expected == observed for expected, observed in pairs])


def trajectory_match(pairs: Sequence[tuple[Sequence[ToolStep], Sequence[ToolStep]]]) -> float:
    """Share of scenarios whose tools match exactly: same names, statuses and order."""
    return _share([list(expected) == list(observed) for expected, observed in pairs])


def approval_correctness(cases: Sequence[ApprovalCase]) -> float:
    """Share of scenarios where the policy outcome and every final state were as expected.

    The states are the refund's, the approval's and the conversation's, so a refund that moved
    without its approval, or an approval that did not release the conversation, counts wrong.
    """
    return _share(
        [
            case.expected_policy == case.observed_policy
            and case.expected_final == case.observed_final
            for case in cases
        ]
    )
