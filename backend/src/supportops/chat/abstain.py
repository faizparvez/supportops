"""Say "I don't know" in code, before any model call, when retrieval is weak (spec 04, R33, R36).

The thresholds come from the eval's sweep (T19), one per scorer: the reranker's raw logits
when it ran, the cosine otherwise.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from supportops.chat.events import AbstainReason, HumanOffer
from supportops.demo.constants import SUPPORT_CONTACT
from supportops.retrieval.retriever import RetrievedChunk


@dataclass(frozen=True)
class Thresholds:
    min_rerank_score: float
    min_cosine: float


def abstain_reason(
    chunks: Sequence[RetrievedChunk], thresholds: Thresholds
) -> AbstainReason | None:
    """Why this turn should abstain without a model call, or None to answer.

    Only the top chunk is compared, with the score of the scorer that ranked it: a rerank score
    when the reranker ran (even if the cosine is high), the cosine otherwise.
    """
    if not chunks:
        return "no_chunks"
    top = chunks[0]
    if top.rerank_score is not None:
        return "low_score" if top.rerank_score < thresholds.min_rerank_score else None
    return "low_score" if top.cosine < thresholds.min_cosine else None


def possessive(name: str) -> str:
    """ "Planloom's" but "Veloura Outfitters'": a name ending in s takes only an apostrophe."""
    return f"{name}'" if name.endswith(("s", "S")) else f"{name}'s"


def abstain_message(tenant_name: str) -> str:
    """The fixed "not in the documents" answer, with a human offer (R36)."""
    return (
        f"I couldn't find this in {possessive(tenant_name)} documents."
        " Would you like me to connect you with a person?"
    )


def human_offer(tenant_settings: Mapping[str, Any]) -> HumanOffer:
    """The "Talk to a person" offer, with the tenant's support contact from its settings."""
    return HumanOffer(
        label="Talk to a person", contact=str(tenant_settings.get(SUPPORT_CONTACT, ""))
    )
