"""The golden retrieval set is well formed and still matches the seed documents (AC11, R15).

A gold snippet that can no longer be found in its document fails here, so an edited policy
can't silently break the eval (eval plan §1.1).
"""

from pathlib import Path

import pytest

from eval.dataset import DEFAULT_RETRIEVAL_PATH, RetrievalCase, load_retrieval
from eval.metrics import normalize
from supportops.seed.data import PLANLOOM, VELOURA

CASES = load_retrieval(DEFAULT_RETRIEVAL_PATH)
ANSWERABLE = [case for case in CASES if case.answerable]
UNANSWERABLE = [case for case in CASES if not case.answerable]
VELOURA_DOCUMENTS = {document.key: document for document in VELOURA.documents}


def contains(text: str, snippet: str) -> bool:
    """The snippet's tokens appear in the text in order (eval plan normalisation)."""
    haystack, needle = normalize(text), normalize(snippet)
    return any(haystack[i : i + len(needle)] == needle for i in range(len(haystack)))


def test_counts() -> None:
    assert len(ANSWERABLE) >= 20
    assert len(UNANSWERABLE) >= 5


def test_ids_are_unique() -> None:
    ids = [case.id for case in CASES]
    assert len(ids) == len(set(ids))


def test_answerable_cases_have_gold_and_a_reference_answer() -> None:
    for case in ANSWERABLE:
        assert case.gold, case.id
        assert case.reference_answer, case.id
        assert case.tags, case.id


def test_unanswerable_cases_have_no_gold() -> None:
    for case in UNANSWERABLE:
        assert case.gold == (), case.id
        assert case.reference_answer is None, case.id
        assert case.tags, case.id


@pytest.mark.parametrize("case", ANSWERABLE, ids=lambda c: c.id)
def test_every_gold_snippet_is_in_its_seed_document(case: RetrievalCase) -> None:
    for gold in case.gold:
        assert gold.doc_id in VELOURA_DOCUMENTS, f"{case.id}: unknown doc_id {gold.doc_id}"
        document = VELOURA_DOCUMENTS[gold.doc_id]
        text = VELOURA.document_bytes(document).decode("utf-8")
        assert contains(text, gold.snippet), f"{case.id}: snippet not in {gold.doc_id}"


def test_every_veloura_starter_question_is_an_answerable_record() -> None:
    questions = {case.question for case in ANSWERABLE}
    assert set(VELOURA.starter_questions) <= questions


def test_at_least_two_unanswerable_questions_are_about_the_other_tenant() -> None:
    other_tenant = [case for case in UNANSWERABLE if "other-tenant" in case.tags]
    assert len(other_tenant) >= 2
    assert {case.question for case in other_tenant} & set(PLANLOOM.starter_questions)


def test_records_with_missing_fields_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "bad.jsonl"
    path.write_text('{"id": "x", "question": "q?"}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="x"):
        load_retrieval(path)
