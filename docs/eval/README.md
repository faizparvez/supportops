# Eval results

Each run of `venv/Scripts/python -m eval.run --suite <name>` writes one JSON file to
[`results/`](results/), named `<date>-<short sha>.json`. The plan behind the numbers is
[`docs/03-eval-plan.md`](../03-eval-plan.md); the commands are in [`eval/README.md`](../../eval/README.md).

Every number comes with `n`, the number of questions it was measured on. The golden set is small
(29 answerable and 7 unanswerable questions in `retrieval@v2`), so one question moves recall by
about 4 points. The vector index (HNSW) is approximate and rebuilt on each run, so the
reranker-off ranks can move a little between runs of the same commit.

## History

One row per milestone. Deterministic suite only (no LLM), Veloura's seed documents,
embedder `BAAI/bge-small-en-v1.5`, reranker `Xenova/ms-marco-MiniLM-L-6-v2`.

| Milestone | Result file | recall@5 on / off | MRR on / off | Abstention recall / false rate (rerank) | Abstention recall / false rate (cosine) | Leaks | Rerank p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| M3 (`retrieval@v1`) | [2026-12-21-166fcd8](results/2026-12-21-166fcd8.json) | 0.963 / 0.963 (n=27) | 0.944 / 0.898 (n=27) | 1.0 (n=7) / 0.0 (n=27) | 0.857 (n=7) / 0.0 (n=27) | 0 in 340 chunks | 444 / 636 ms (n=34) |
| M3 (`retrieval@v2`) | [2026-12-23-97a1b97](results/2026-12-23-97a1b97.json) | 0.966 / 0.897 (n=29) | 0.925 / 0.767 (n=29) | 1.0 (n=7) / 0.034 (n=29) | 0.857 (n=7) / 0.0 (n=29) | 0 in 360 chunks | 475 / 656 ms (n=36) |

The `retrieval@v1` row is kept for history; v1 and v2 are different question sets, so their
numbers aren't directly comparable. v2 added the 30-day sentence to the returns document and two
customer-phrased questions (ret-028, ret-029).

## Thresholds

The abstain thresholds in `config.py` come from the latest deterministic result,
[2026-12-23-97a1b97](results/2026-12-23-97a1b97.json): the best abstention recall with a
false-abstention rate of at most 10%, then the midpoint of the gap below the lowest sweep threshold
that reaches it (spec 04, R33, revised 2026-12-21). The result file records the gap's edges
(`gap_low` is the highest unanswerable top score the threshold can still catch within the 10%
false-abstention limit, `gap_high` the lowest answerable top score above it), and `test_config`
checks that each configured value lies strictly inside its gap. A threshold is valid only for the
scorer and models it was tuned on, which the result file records.

**The thresholds rest on 7 unanswerable questions.** One more near-miss question could move the
lower edge, so treat the values as a starting point that the golden set supports, not a tuned
constant.

**The cosine gap moves between runs.** The HNSW index is approximate and rebuilt on each run, so an
answerable question's best cosine sometimes comes out lower: the cosine gap's upper edge has moved
by about 0.015 (0.648 to 0.663) between runs of the same code, and the midpoint with it. Any value
inside the gap gives the same decisions, which is why the test checks the gap and not the midpoint.
For the same reason the reranker-off numbers vary from run to run: across three `retrieval@v2`
runs, recall@5 was between 0.897 and 0.931 and MRR between 0.767 and 0.819 (n=29). The reranker-on
numbers were identical in all three (recall@5 0.966, MRR 0.925), and so was the rerank gap.

| Scorer | Value | Used when |
| --- | --- | --- |
| `rerank` | -5.131 | `RERANKER_ENABLED=true` |
| `cosine` | 0.6254 | `RERANKER_ENABLED=false` |

## Known failures

- **ret-029** "My sneakers came two weeks ago and don't fit. Is it too late to return them?"
  (answerable). Its best rerank score is -6.43, below the hardest unanswerable question's -6.29,
  so no rerank threshold can answer it without also answering an unanswerable question, and the
  "30-day window" passage isn't in its top 5. It counts as the one recall@5 miss and the one false
  abstention in `retrieval@v2`. A fix needs query rewriting (turning the customer's story into
  "return window") or document wording that matches how customers ask; a threshold change can't
  fix it.
- **One near-miss unanswerable question with the reranker off.** Its top cosine is about 0.72
  (0.7198), higher than 6 of the 29 answerable questions' top cosine: catching it would refuse
  those 6 (about 21%), over the 10% limit. So cosine abstention recall is 0.857 (6 of 7); with the
  reranker on, all 7 unanswerable questions abstain.
