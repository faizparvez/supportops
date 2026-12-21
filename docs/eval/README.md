# Eval results

Each run of `venv/Scripts/python -m eval.run --suite <name>` writes one JSON file to
[`results/`](results/), named `<date>-<short sha>.json`. The plan behind the numbers is
[`docs/03-eval-plan.md`](../03-eval-plan.md); the commands are in [`eval/README.md`](../../eval/README.md).

Every number comes with `n`, the number of questions it was measured on. The golden set is small
(27 answerable and 7 unanswerable questions in `retrieval@v1`), so one question moves recall by
about 4 points. The vector index (HNSW) is approximate and rebuilt on each run, so the
reranker-off ranks can move a little between runs of the same commit.

## History

One row per milestone. Deterministic suite only (no LLM), Veloura's seed documents,
embedder `BAAI/bge-small-en-v1.5`, reranker `Xenova/ms-marco-MiniLM-L-6-v2`.

| Milestone | Result file | recall@5 on / off | MRR on / off | Abstention recall / false rate (rerank) | Abstention recall / false rate (cosine) | Leaks | Rerank p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M3 | [2026-12-21-166fcd8](results/2026-12-21-166fcd8.json) | 0.963 / 0.963 (n=27) | 0.944 / 0.898 (n=27) | 1.0 (n=7) / 0.0 (n=27) | 0.857 (n=7) / 0.0 (n=27) | 0 in 340 chunks | 444 / 636 ms (n=34) |

## Thresholds

The abstain thresholds in `config.py` come from the latest deterministic result: the best
abstention recall with a false-abstention rate of at most 10%, then the midpoint of the gap below
the lowest sweep threshold that reaches it (spec 04, R33, revised 2026-12-21). A threshold is
valid only for the scorer and models it was tuned on, which the result file records.

| Scorer | Value | Used when |
| --- | --- | --- |
| `rerank` | -4.0984 | `RERANKER_ENABLED=true` |
| `cosine` | 0.6382 | `RERANKER_ENABLED=false` |
