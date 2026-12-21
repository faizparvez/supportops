"""Reciprocal Rank Fusion and the distance re-sort, on hand-made rank lists (AC8, R9, R11)."""

from uuid import UUID

import pytest

from supportops.retrieval.fusion import Fused, rank_by_distance, rrf_fuse


def uid(n: int) -> UUID:
    """Readable, ordered IDs: uid(1) < uid(2) < ..."""
    return UUID(int=n)


def test_score_is_the_sum_of_reciprocal_ranks_from_one() -> None:
    fused = rrf_fuse([uid(1), uid(2)], [uid(2), uid(3)], rrf_k=60, limit=10)

    scores = {f.chunk_id: f.score for f in fused}
    assert scores[uid(1)] == pytest.approx(1 / 61)
    assert scores[uid(2)] == pytest.approx(1 / 62 + 1 / 61)
    assert scores[uid(3)] == pytest.approx(1 / 62)


def test_ranks_are_kept_per_list() -> None:
    fused = rrf_fuse([uid(1), uid(2)], [uid(2)], rrf_k=60, limit=10)

    assert fused[0] == Fused(chunk_id=uid(2), vector_rank=2, fts_rank=1, score=1 / 62 + 1 / 61)
    assert fused[1] == Fused(chunk_id=uid(1), vector_rank=1, fts_rank=None, score=1 / 61)


def test_a_chunk_in_both_lists_beats_one_with_the_same_rank_in_one_list() -> None:
    fused = rrf_fuse([uid(1), uid(2)], [uid(9), uid(2)], rrf_k=60, limit=10)

    assert fused[0].chunk_id == uid(2)


def test_equal_scores_are_ordered_by_chunk_id() -> None:
    # uid(5) is first in the vector list, uid(4) first in full text: equal scores.
    fused = rrf_fuse([uid(5)], [uid(4)], rrf_k=60, limit=10)

    assert [f.chunk_id for f in fused] == [uid(4), uid(5)]


def test_limit_is_respected() -> None:
    fused = rrf_fuse(
        [uid(n) for n in range(1, 8)], [uid(n) for n in range(5, 12)], rrf_k=60, limit=3
    )

    assert len(fused) == 3


def test_empty_lists_fuse_to_nothing() -> None:
    assert rrf_fuse([], [], rrf_k=60, limit=5) == []


def test_rank_by_distance_re_sorts_out_of_order_candidates() -> None:
    candidates = [(uid(3), 0.30), (uid(1), 0.10), (uid(2), 0.20)]

    assert rank_by_distance(candidates) == [uid(1), uid(2), uid(3)]


def test_rank_by_distance_breaks_ties_by_id() -> None:
    candidates = [(uid(7), 0.5), (uid(2), 0.5), (uid(4), 0.1)]

    assert rank_by_distance(candidates) == [uid(4), uid(2), uid(7)]
