# ADR-0005: Own retrieval tables with hybrid SQL search

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Answers must be grounded in the tenant's own documents, with citations (brief: "accurate, cited answers"). Retrieval must never cross tenants. Exact-term queries such as order IDs, SKUs and policy names do poorly with vectors alone.

## Options considered

1. **Own tables + hybrid SQL.** `documents` and `chunks(id, tenant_id, document_id, ordinal, text, embedding vector(384), embedding_model, tsv tsvector, metadata jsonb)`. An HNSW index serves vector search and a GIN index serves full-text search. The two result lists are merged with Reciprocal Rank Fusion (RRF). Covered by RLS.
2. **`langchain-postgres` PGVector store.** Quick to start, but its schema is fixed and collection-based, it doesn't fit our RLS policies, and it hides the SQL.

## Decision

Use **our own tables and SQL**:

- A function `hybrid_search(tenant_id, query_text, query_vec, k)` runs a vector top-k and a full-text top-k, then fuses them with RRF.
- A thin LangChain `BaseRetriever` subclass wraps it so it plugs into the graph.
- The embedding model ID is stored on every chunk, and queries refuse to mix models.

## Consequences and tradeoffs

- More SQL to write and test. In exchange, every retrieval step is visible, testable and tenant-scoped by both the repository layer and RLS.
- Retrieval quality is measured with recall@k and MRR in the evaluation harness (ADR-0020).

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Runs inside Neon. |
| CPU / Windows laptop | No extra service. |
| Hiring signal | Hybrid search + RRF is a strong talking point. |
| Explainable | Plain SQL, no framework magic. |

## Revisit when

The corpus outgrows pgvector HNSW performance on Neon Free (unlikely at demo scale).

## Sources

- https://zc277584121.github.io/rag/2026/03/20/embedding-models-benchmark-2026.html
