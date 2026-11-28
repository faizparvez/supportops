# ADR-0009: Local CPU embeddings with fastembed + bge-small-en-v1.5

- **Status:** Accepted. English-only for v1 confirmed by the author 2026-11-28.
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: Render's 512 MB marked unconfirmed)

## Context

Retrieval needs embeddings for document chunks at ingestion and for queries at chat time. There is no GPU. Production runs on Render free, with Oracle as the fallback (ADR-0023). Render's RAM is 512 MB per third-party reports, **unconfirmed** until checked on Render's own pricing page or dashboard. The index and the queries **must use the same model**, or similarity scores are meaningless.

## Options considered

1. **fastembed (ONNX Runtime) + `BAAI/bge-small-en-v1.5`.** 33M params, 384 dims, 512-token limit. No PyTorch, small install, fast on CPU.
2. **sentence-transformers.** Flexible, but pulls in PyTorch (a ~1-2 GB install and higher RAM).

Hosting embeddings through a free API instead of on the server was also evaluated:

| API option | Verdict |
|---|---|
| Cloudflare Workers AI (`@cf/baai/bge-small-en-v1.5`, 10k neurons a day, free, hard cap, no card) | **Best API option, documented but not built.** It serves the same open model, so a switch needs no re-index, after verifying the vectors match (cosine > 0.99 on a sample). |
| Voyage (large free token allowance) | Ruled out: 3 RPM without a payment method. |
| Gemini embeddings | Ruled out: shares the Gemini project's quota, free-tier data is used to improve Google products, and it is proprietary, so switching away means a full re-index. |
| Jina (~100 RPM free key) | Workable but proprietary: the same re-index lock-in. |

## Decision

Use **fastembed with `BAAI/bge-small-en-v1.5`**, running in-process:

- An `Embedder` interface exposes `model_id` and `embed(texts)`, and the `model_id` is stored on every chunk row.
- onnxruntime threads are capped (default 4) so the laptop stays responsive.
- The models are baked into the Docker image. A repo-local, gitignored cache directory avoids Hugging Face symlink problems on Windows.

## Consequences and tradeoffs

- English-only, which matches the demo tenant.
- If retrieval evals are weak, try `granite-embedding-small-english-r2` (47M params) and re-index.
- If memory fails on Render, the plan is to move hosts (ADR-0023) rather than switch to an API.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open model, local inference. |
| CPU / Windows laptop | ONNX on CPU, small model. |
| Hiring signal | Index/query model consistency is a key RAG insight. |
| Explainable | One model, one interface, model ID on every row. |

## Revisit when

Multilingual support is required, retrieval evals show embedding-limited recall, or memory forces the Cloudflare option.

## Sources

- https://zc277584121.github.io/rag/2026/03/20/embedding-models-benchmark-2026.html
- https://supermemory.ai/blog/best-open-source-embedding-models-benchmarked-and-ranked/
- https://developers.cloudflare.com/workers-ai/platform/pricing/
- https://docs.voyageai.com/docs/rate-limits , https://www.mongodb.com/docs/voyageai/management/rate-limits/
- https://www.ainomam.com/post/embedding-model-api-free-2026
