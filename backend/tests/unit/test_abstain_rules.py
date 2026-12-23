"""When to abstain before calling a model, and what the customer is offered (spec 04, AC25, R33,
R36)."""

from support.chunks import make_chunk
from supportops.chat.abstain import Thresholds, abstain_message, abstain_reason, human_offer
from supportops.chat.events import HumanOffer

THRESHOLDS = Thresholds(min_rerank_score=0.0, min_cosine=0.7)


def test_no_chunks() -> None:
    assert abstain_reason([], THRESHOLDS) == "no_chunks"


def test_a_rerank_score_is_what_counts_even_with_a_high_cosine() -> None:
    low = [make_chunk(1, rerank_score=-3.0, cosine=0.99)]
    high = [make_chunk(1, rerank_score=2.0, cosine=0.1)]

    assert abstain_reason(low, THRESHOLDS) == "low_score"
    assert abstain_reason(high, THRESHOLDS) is None


def test_without_a_rerank_score_the_cosine_counts() -> None:
    assert abstain_reason([make_chunk(1, cosine=0.69)], THRESHOLDS) == "low_score"
    assert abstain_reason([make_chunk(1, cosine=0.7)], THRESHOLDS) is None


def test_only_the_top_chunk_is_compared() -> None:
    chunks = [make_chunk(1, rerank_score=1.0), make_chunk(2, rerank_score=-9.0)]

    assert abstain_reason(chunks, THRESHOLDS) is None


def test_the_abstain_message_is_fixed_text() -> None:
    assert abstain_message("Planloom") == (
        "I couldn't find this in Planloom's documents."
        " Would you like me to connect you with a person?"
    )


def test_a_name_ending_in_s_takes_only_an_apostrophe() -> None:
    assert abstain_message("Veloura Outfitters") == (
        "I couldn't find this in Veloura Outfitters' documents."
        " Would you like me to connect you with a person?"
    )


def test_the_human_offer_reads_the_support_contact() -> None:
    offer = human_offer({"support_contact": "help@veloura.example", "other": 1})

    assert offer == HumanOffer(label="Talk to a person", contact="help@veloura.example")
