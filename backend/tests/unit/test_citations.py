"""The citation check in code: markers map to real chunks or the answer fails
(spec 04, AC24, R32, R34)."""

import pytest

from support.chunks import make_chunk
from supportops.chat.citations import Citation, check_citations, excerpt, normalise_markers

LABELS = {n: make_chunk(n, title=f"Doc {n}", text=f"Passage {n} text.") for n in range(1, 6)}


def labels_of(answer: str) -> list[int]:
    return [c.label for c in check_citations(answer, LABELS).cited]


@pytest.mark.parametrize(
    ("answer", "passed", "cited"),
    [
        ("Returns take 30 days [1][3].", True, [1, 3]),
        ("Returns take 30 days [1, 3].", True, [1, 3]),
        ("Returns take 30 days [1,3].", True, [1, 3]),
        ("A [3]. B [1]. C [3].", True, [3, 1]),
        ("Returns take 30 days [6].", False, []),
        ("Returns take 30 days [0].", False, []),
        ("Returns take 30 days [1][6].", False, []),
        ("Returns take 30 days [1, 6].", False, []),
        ("Returns take 30 days.", False, []),
        ("", False, []),
    ],
)
def test_the_citation_table(answer: str, passed: bool, cited: list[int]) -> None:
    check = check_citations(answer, LABELS)

    assert check.passed is passed
    assert [c.label for c in check.cited] == cited


@pytest.mark.parametrize(
    ("answer", "passed", "cited"),
    [
        # Forms gpt-oss-120b and other models write instead of [n] (2026-12-23 diagnostic).
        ("Delivery takes 3 to 5 days【1】.", True, [1]),
        ("Delivery takes 3 to 5 days【1†L3-L5】.", True, [1]),
        ("Delivery takes 3 to 5 days\uff3b1\uff3d.", True, [1]),
        ("Delivery takes 3 to 5 days [\uff11].", True, [1]),
        ("Delivery takes 3 to 5 days [1-3].", True, [1, 2, 3]),
        ("Delivery takes 3 to 5 days [1\u20133].", True, [1, 2, 3]),
        ("Delivery takes 3 to 5 days [1†source].", True, [1]),
        ("Delivery takes 3 to 5 days [2\u20113].", True, [2, 3]),
        # The rule itself doesn't loosen: labels must exist, ranges must ascend.
        ("Delivery takes 3 to 5 days【7】.", False, []),
        ("Delivery takes 3 to 5 days [1-7].", False, []),
        ("Delivery takes 3 to 5 days [3-1].", False, []),
        ("Delivery takes 3 to 5 days [1]. Also [3-1].", False, []),
        ("Delivery takes 3 to 5 days [2-2].", False, []),
        ("Delivery takes 3 to 5 days [1-999999999].", False, []),
        ("Delivery takes 3 to 5 days.", False, []),
    ],
)
def test_tolerated_marker_forms(answer: str, passed: bool, cited: list[int]) -> None:
    check = check_citations(answer, LABELS)

    assert check.passed is passed
    assert [c.label for c in check.cited] == cited


def test_the_check_returns_the_normalised_text_to_save() -> None:
    raw = (
        "Standard delivery takes\u202f3\u202fto\u202f5\u202fbusiness days【1】 and more【2†L1-L4】."
    )

    check = check_citations(raw, LABELS)

    assert check.text == "Standard delivery takes 3 to 5 business days[1] and more[2]."


def test_normalise_markers_leaves_plain_answers_alone() -> None:
    text = "You have 30 days to return it [1][3], and we refund within 5 days [2, 4]."

    assert normalise_markers(text) == text


def test_a_passing_check_maps_labels_to_chunks_and_titles() -> None:
    check = check_citations("Yes [1][3].", LABELS)

    assert check.cited == [
        Citation(
            label=n,
            chunk_id=LABELS[n].chunk_id,
            document_id=LABELS[n].document_id,
            title=f"Doc {n}",
            excerpt=f"Passage {n} text.",
        )
        for n in (1, 3)
    ]


def test_brackets_that_are_not_numbers_are_not_markers() -> None:
    assert not check_citations("See [here] and [a1].", LABELS).passed


def test_excerpt_keeps_short_text_whole() -> None:
    assert excerpt("Short passage.") == "Short passage."


def test_excerpt_cuts_at_a_word_boundary_and_appends_an_ellipsis() -> None:
    text = "word " * 100

    cut = excerpt(text, limit=23)

    assert cut == "word word word word…"
    assert len(cut) <= 24


def test_excerpt_of_one_long_word_cuts_inside_it() -> None:
    assert excerpt("x" * 50, limit=10) == "x" * 10 + "…"
