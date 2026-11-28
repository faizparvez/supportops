# ADR-0020: Own evaluation harness plus Ragas for LLM-judged metrics

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

The brief requires a fixed test set that is rerun whenever something changes, with published numbers for:

- retrieval quality
- answer faithfulness
- correct tool use and approvals
- attacks blocked

The free LLM quotas make judge-heavy evals expensive to run often.

## Options considered

1. **Own pytest-based harness for the deterministic metrics, plus Ragas for faithfulness and answer relevancy only.**
2. **DeepEval.** Pytest-native, with G-Eval custom judges. Broader, but most of our metrics don't need an LLM judge.

## Decision

- **Dataset:** versioned files in `eval/datasets/`:
  - questions with known source chunks
  - action scenarios with expected tool trajectories and approval outcomes
  - attack prompts and poisoned documents
- **Deterministic metrics** (no LLM, run on every PR in CI):
  - retrieval recall@k and MRR, with and without the reranker
  - tool-trajectory and approval correctness
  - attack-block rate
  - "I don't know" correctness on unanswerable questions
- **LLM-judged metrics** (manual or nightly dispatch): Ragas faithfulness and answer relevancy. The judge model comes from a different provider than the answering model, and responses are cached to save quota.
- **Results:**
  - written to `docs/eval/results/<date>-<git-sha>.json`
  - rendered as a markdown summary for the README
  - optionally sent to Langfuse as scores

## Consequences and tradeoffs

- Ragas APIs churn, so the version is pinned and it lives in an optional `eval` dependency group.
- Most metrics are cheap and repeatable. LLM-judged numbers are run less often.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Deterministic metrics cost nothing; judge calls are budgeted. |
| CPU / Windows laptop | Light. |
| Hiring signal | Measured quality with published numbers is the brief's core differentiator. |
| Explainable | Each metric is a small, readable function. |

## Revisit when

We need custom natural-language judges at scale, which DeepEval's G-Eval does well.

## Sources

- https://www.analyticsvidhya.com/blog/2026/07/rag-evaluation-frameworks/
- https://buttondown.com/ultradune/archive/eval-006-llm-evaluation-tools-ragas-vs-deepeval
