"""Check an answer's citations in code, not by trusting the model (spec 04, R32, R34).

The model only ever saw labels [1]..[n]. Every marker must name one of them, and at least one
marker must be present; otherwise the answer is replaced by the abstain message.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from supportops.retrieval.retriever import RetrievedChunk

# "[1]", "[1][3]" (two markers) and "[1, 3]" (one marker, two labels).
MARKER = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")


@dataclass(frozen=True)
class Citation:
    """One cited passage, as the client shows it and the message stores it."""

    label: int
    chunk_id: UUID
    document_id: UUID
    title: str
    excerpt: str


@dataclass(frozen=True)
class CitationCheck:
    passed: bool
    cited: list[Citation]


def check_citations(answer: str, labels: Mapping[int, RetrievedChunk]) -> CitationCheck:
    """Pass only if the answer has a marker and every label in it was in the prompt.

    Cited labels are unique, in the order they first appear. A failed check cites nothing.
    """
    found: list[int] = []
    for marker in MARKER.finditer(answer):
        for part in marker.group(1).split(","):
            label = int(part)
            if label not in labels:
                return CitationCheck(passed=False, cited=[])
            if label not in found:
                found.append(label)
    if not found:
        return CitationCheck(passed=False, cited=[])
    return CitationCheck(
        passed=True,
        cited=[
            Citation(
                label=label,
                chunk_id=labels[label].chunk_id,
                document_id=labels[label].document_id,
                title=labels[label].title,
                excerpt=excerpt(labels[label].text),
            )
            for label in found
        ],
    )


def excerpt(text: str, limit: int = 200) -> str:
    """The start of a passage for a citation tooltip, cut at a word boundary with "…"."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space > 0:
        cut = cut[:space]
    return cut.rstrip() + "…"
