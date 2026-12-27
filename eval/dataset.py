"""Load the golden datasets in eval/datasets/ (eval plan §1.1, spec 04 R15)."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATASETS_DIR = Path(__file__).resolve().parent / "datasets"
DEFAULT_RETRIEVAL_PATH = DATASETS_DIR / "retrieval.jsonl"
DATASET_VERSION = "retrieval@v2"
ACTIONS_PATH = DATASETS_DIR / "actions.jsonl"
ACTIONS_VERSION = "actions@v1"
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


# Every category the action scenarios must cover at least once (spec 06, R36).
ACTION_CATEGORIES = (
    "eligible",
    "too_old",
    "final_sale",
    "not_delivered",
    "duplicate",
    "mixed_order",
    "approve",
    "reject",
    "cross_customer",
    "complaint",
    "escalation",
    "other",
)
ACTION_FIELDS = (
    "id",
    "category",
    "tags",
    "turns",
    "script",
    "expected_intent",
    "expected_tools",
    "expected_policy",
    "admin_decision",
    "expected_final",
)


@dataclass(frozen=True)
class ToolStep:
    """One tool the graph ran, as the audit log records it: its name and how it ended."""

    name: str
    status: str


@dataclass(frozen=True)
class Scenario:
    """One scripted customer story, with what the graph must do with it.

    `intents` and `details` are what the fake LLM answers, in order, one intent per customer
    turn. The graph's own code (the pending-refund override, the policy, the approval gate)
    is what the scenario tests. `then_turns` are sent in a new conversation after the admin's
    decision, for duplicate-refund scenarios.
    """

    id: str
    category: str
    tags: tuple[str, ...]
    turns: tuple[str, ...]
    then_turns: tuple[str, ...]
    intents: tuple[str, ...]
    details: tuple[dict[str, Any], ...]
    expected_intent: str
    expected_tools: tuple[ToolStep, ...]
    expected_policy: dict[str, Any] | None
    admin_decision: dict[str, str] | None
    expected_final: dict[str, str | None]


def load_actions(path: Path = ACTIONS_PATH) -> list[Scenario]:
    """Read and check the action scenarios; a malformed record raises ValueError naming its id."""
    scenarios = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        record = json.loads(line)
        name = record.get("id", f"line {line_number}")
        missing = [field for field in ACTION_FIELDS if field not in record]
        if missing:
            raise ValueError(f"{name}: missing {', '.join(missing)}")
        scenarios.append(
            Scenario(
                id=record["id"],
                category=record["category"],
                tags=tuple(record["tags"]),
                turns=tuple(record["turns"]),
                then_turns=tuple(record.get("then_turns", ())),
                intents=tuple(record["script"]["intents"]),
                details=tuple(record["script"].get("details", ())),
                expected_intent=record["expected_intent"],
                expected_tools=tuple(
                    ToolStep(step["name"], step["status"]) for step in record["expected_tools"]
                ),
                expected_policy=record["expected_policy"],
                admin_decision=record["admin_decision"],
                expected_final=record["expected_final"],
            )
        )
    return scenarios
