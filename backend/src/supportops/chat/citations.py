"""Check an answer's citations in code, not by trusting the model (spec 04, R32, R34).

The model only ever saw labels [1]..[n]. Every marker must name one of them, and at least one
marker must be present; otherwise the answer is replaced by the abstain message.
"""

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from supportops.retrieval.retriever import RetrievedChunk

# One part of a marker: a label "3" or an ascending range "1-3" (hyphen, U+2010 or en dash).
_PART = r"\d+(?:\s*[-\u2010\u2013]\s*\d+)?"
# "[1]", "[1][3]" (two markers), "[1, 3]" (one marker, two labels) and "[1-3]" (a range).
MARKER = re.compile(rf"\[({_PART}(?:\s*,\s*{_PART})*)\]")
_RANGE = re.compile(r"(\d+)\s*[-\u2010\u2013]\s*(\d+)")
# gpt-oss writes its trained 【1】 / 【1†L3-L5】 style about half the time (2026-12-23 diagnostic).
_LENTICULAR = re.compile(r"\u3010([^\u3010\u3011]*)\u3011")
_DAGGER_SUFFIX = re.compile(r"\[(\d+)\u2020[^\]]*\]")


def normalise_markers(text: str) -> str:
    """Rewrite the citation syntaxes models use instead of [n] into [n], before the check.

    NFKC turns fullwidth brackets and digits into ASCII and narrow no-break spaces into spaces;
    lenticular brackets become square ones; a "†…" location suffix inside a marker is dropped.
    Only the syntax widens: which labels are allowed is still decided by `check_citations`.
    """
    text = unicodedata.normalize("NFKC", text)
    text = _LENTICULAR.sub(r"[\1]", text)
    return _DAGGER_SUFFIX.sub(r"[\1]", text)


def _labels_in(part: str, allowed: int) -> list[int] | None:
    """The labels one marker part names, or None for a range that isn't ascending or is longer
    than the turn's label map (so a huge range can't make us loop)."""
    found = _RANGE.fullmatch(part.strip())
    if found is None:
        return [int(part)]
    low, high = int(found.group(1)), int(found.group(2))
    if low >= high or high - low >= allowed:
        return None
    return list(range(low, high + 1))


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
    # The answer after normalise_markers: what is saved when the check passes.
    text: str


def check_citations(answer: str, labels: Mapping[int, RetrievedChunk]) -> CitationCheck:
    """Pass only if the answer has a marker and every label in it was in the prompt.

    The answer is normalised first (normalise_markers). Cited labels are unique, in the order
    they first appear. A failed check cites nothing.
    """
    text = normalise_markers(answer)
    failed = CitationCheck(passed=False, cited=[], text=text)
    found: list[int] = []
    for marker in MARKER.finditer(text):
        for part in marker.group(1).split(","):
            named = _labels_in(part, len(labels))
            if named is None:
                return failed
            for label in named:
                if label not in labels:
                    return failed
                if label not in found:
                    found.append(label)
    if not found:
        return failed
    return CitationCheck(
        text=text,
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
