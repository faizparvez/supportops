# ADR-0010: Cross-encoder reranking with ms-marco-MiniLM-L-6-v2

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: Render's 512 MB marked unconfirmed)
- **Revised:** 2026-12-22 (M3, spec 04): measured in the deterministic eval (CI-equivalent run, 2026-12-21, `docs/eval/results/2026-12-21-166fcd8.json`): reranking 20 candidates takes **p50 444 ms, p95 636 ms** (n=34) on CPU. The reranker stays on by default (`RERANKER_ENABLED`), and the eval reports recall@5 and MRR with it on and off.

## Context

Hybrid retrieval (ADR-0005) returns about 20 candidates. A cross-encoder reranker improves precision for the top few chunks that go into the prompt, which reduces hallucination risk and prompt tokens. It must run on CPU and fit the production host: Render free, at 512 MB per third-party reports, **unconfirmed** until checked on Render's own pricing page or dashboard (ADR-0023).

## Options considered

1. **`Xenova/ms-marco-MiniLM-L-6-v2` via fastembed `TextCrossEncoder`.** 22M params, ONNX, same runtime as the embeddings.
2. **`BAAI/bge-reranker-base`.** 278M params. Likely more accurate, but too heavy for 512 MB.

## Decision

Use **MiniLM-L6 through fastembed**:

- Rerank the top 20 down to 5.
- Controlled by a `RERANKER_ENABLED` flag, so production can turn it off if memory is tight.
- No published CPU latency figures were found, so p50/p95 latency on this laptop is measured in the first milestone.

## Consequences and tradeoffs

- Adds a few hundred ms of CPU per query (to be measured).
- The evaluation harness reports retrieval metrics with and without reranking, so the gain is proven, not assumed.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open model. |
| CPU / Windows laptop | 22M-param ONNX model. |
| Hiring signal | Two-stage retrieval (recall, then precision) is standard. |
| Explainable | "Bi-encoder recalls, cross-encoder ranks." |

## Revisit when

Evals show the reranker adds no gain, or we move to the Oracle host, where `bge-reranker-base` becomes affordable.

## Sources

- https://zc277584121.github.io/rag/2026/03/20/embedding-models-benchmark-2026.html
