"""Load the golden datasets in eval/datasets/ (eval plan §1.1, spec 04 R15)."""

import json
from dataclasses import dataclass
from pathlib import Path

DATASETS_DIR = Path(__file__).resolve().parent / "datasets"
DEFAULT_RETRIEVAL_PATH = DATASETS_DIR / "retrieval.jsonl"
DATASET_VERSION = "retrieval@v1"
REQUIRED_FIELDS = ("id", "question", "answerable", "gold", "reference_answer", "tags")


@dataclass(frozen=True)
class GoldSnippet:
    """Where the answer lives: a seed document key and text it contains (not a chunk ID)."""

    doc_id: str
    snippet: str


@dataclass(frozen=True)
class RetrievalCase:
    """One golden question. Unanswerable ones have no gold and no reference answer."""

    id: str
    question: str
    answerable: bool
    gold: tuple[GoldSnippet, ...]
    reference_answer: str | None
    tags: tuple[str, ...]


def load_retrieval(path: Path = DEFAULT_RETRIEVAL_PATH) -> list[RetrievalCase]:
    """Read and check a JSONL file; a malformed record raises ValueError naming its id."""
    cases = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        record = json.loads(line)
        name = record.get("id", f"line {line_number}")
        missing = [field for field in REQUIRED_FIELDS if field not in record]
        if missing:
            raise ValueError(f"{name}: missing {', '.join(missing)}")
        gold = tuple(GoldSnippet(doc_id=g["doc_id"], snippet=g["snippet"]) for g in record["gold"])
        if bool(record["answerable"]) != bool(gold):
            raise ValueError(f"{name}: answerable records need gold, unanswerable ones none")
        cases.append(
            RetrievalCase(
                id=record["id"],
                question=record["question"],
                answerable=bool(record["answerable"]),
                gold=gold,
                reference_answer=record["reference_answer"],
                tags=tuple(record["tags"]),
            )
        )
    return cases
