# eval/

Evaluation harness (ADR-0020, `docs/03-eval-plan.md`). M3 adds the golden retrieval set and two
suites. Results are written to `docs/eval/results/` (history in `docs/eval/README.md`).

Layout:

- `datasets/retrieval.jsonl`: the golden questions (answerable ones with a seed document key and
  a gold snippet, unanswerable near-misses and questions about the other tenant)
- `dataset.py`: loads and checks the datasets
- `metrics.py`: recall@k, MRR, snippet overlap, abstention scores, threshold sweeps (pure functions)
- `deterministic.py`: the no-LLM suite (retrieval and abstention)
- `llm_suite.py`: the local-only suite that answers with the real model chain
- `results.py`: the result JSON and the Markdown table
- `run.py`: the command line

## Commands

Run from the repo root in Git Bash.

```bash
# Deterministic suite: no LLM, runs in CI. Needs TEST_DATABASE_URL, TEST_APP_DATABASE_URL and
# the models (bash scripts/download_models.sh).
venv/Scripts/python -m eval.run --suite deterministic
venv/Scripts/python -m eval.run --suite deterministic --output-dir /tmp/eval --summary summary.md
```

```bash
# LLM suite: real provider calls, local only (refuses when CI is set). Uses the dev database
# (APP_DATABASE_URL), so it shares the demo's daily model pools. Needs GROQ_API_KEY, the
# seeded and indexed dev data (python -m supportops.seed, then python -m supportops.jobs --drain).
venv/Scripts/python -m eval.run --suite llm --ids ret-001,ret-002,una-001
venv/Scripts/python -m eval.run --suite llm --model gemini-3.5-flash-lite --ids ret-001
# The demo's primary model (openai/gpt-oss-120b) only with --allow-primary: it spends the pool
# that serves real chat, so the run first prints that pool's usage today to stderr.
# --repeat N runs each question N times and adds a per-question citation-check failure share.
venv/Scripts/python -m eval.run --suite llm --model openai/gpt-oss-120b --allow-primary --repeat 5 --ids ret-001,ret-003
```

**The deterministic suite resets the test database** (`alembic downgrade base`, then
`upgrade head`, then the seeder and the ingestion worker). Never run it at the same time as
pytest, which uses the same database. It never touches the dev database: it refuses to start
without the test URLs.

Exit codes: 0 success; 1 a crash or a cross-tenant leak (any retrieved chunk that isn't
Veloura's); 2 the run refused to start (missing database URL or models; `--suite llm` in CI, even with
`--allow-primary`; `--model openai/gpt-oss-120b` without `--allow-primary`; `--repeat` below 1).

Every number is printed with its `n`: the golden set is small, so a difference of one question
moves a rate by several points.

Eval-only dependencies go in the `eval` dependency group: `uv add --group eval <pkg>`.
