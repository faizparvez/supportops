"""The citation check in code: markers map to real chunks or the answer fails
(spec 04, AC24, R32, R34)."""

import pytest

from support.chunks import make_chunk
from supportops.chat.citations import Citation, check_citations, excerpt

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
