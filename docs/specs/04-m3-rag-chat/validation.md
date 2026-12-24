Result: PASS
Date: 2026-12-24

Validated at `9faa5cc` (local) and CI run `51450377519` on `6a2a9d3` (the commit before HEAD; see Problems 3).

## Checks

| Check | Command | Result |
|---|---|---|
| Ruff lint | `bash scripts/check.sh` (`ruff check .`) | pass: "All checks passed!" |
| Ruff format | `bash scripts/check.sh` (`ruff format --check .`) | pass |
| Mypy | `bash scripts/check.sh` (`mypy`) | pass |
| Pytest, full (unit + integration, Neon `test` branch) | `bash scripts/check.sh` (`pytest`) | pass: 1139 passed, 35 skipped in 46 min. Skips: 33 CI-only superuser tests (`TEST_SUPERUSER_DATABASE_URL` not set) + 2 M0b Render rows (T25 pending) |
| Wheels | `bash scripts/check_wheels.sh` | pass: OK win_amd64, manylinux x86_64, manylinux aarch64 |
| Frontend eslint / tsc / vitest / build | `bash scripts/check.sh` (frontend part) | pass: 9 files, 80 tests; build ok. `scripts/check.sh` exit 0, "All checks passed." |
| Deterministic eval at HEAD | `venv/Scripts/python -m eval.run --suite deterministic` | pass: exit 0, leak_count 0 (n=360). recall@5 0.966 / 0.897 (on/off, n=29), MRR 0.925 / 0.819, abstention recall 1.0 (rerank, n=7) / 0.857 (cosine). Thresholds configured inside the gap: rerank -5.131 in (-6.287, -3.975); cosine 0.6254 in (0.588, 0.648). The result file was moved out of the repo (not committed) |
| CI (GitHub Actions) | `gh run view 51450377519` (`6a2a9d3`) | pass: Image, Backend, Frontend green (Deploy skipped, not main). 1172 passed, 2 skipped (the Render rows); `test_real_model.py` 2 passed; eval table in the job summary; "Cross-tenant leaks: 0 in 164 probes (PASS)" (main: 112) |

## Acceptance criteria

| AC | Evidence | Result |
|---|---|---|
| AC1 | `test_migrations.py` (upgrade, downgrade one step, upgrade), `test_rls_catalog.py`, `test_rls_raw_sql.py` no-TRUNCATE param over the tenant tables + `rate_counters` (CI ran the superuser variant) | pass |
| AC2 | `test_rls_raw_sql.py` (8), `test_foreign_keys.py` (9) | pass |
| AC3 | `test_cleanup.py` (expired customer's conversations and messages gone, unexpired kept) | pass |
| AC4 | `test_ownership.py` (5) | pass |
| AC5 | `test_pgvector_version.py` (2) on Neon locally and `pgvector/pgvector:pg17` in CI | pass |
| AC6 | `test_hybrid_search.py` (tenant B nearest, k results, unset tenant → 0 rows, other `embedding_model` excluded, `SET LOCAL` statements seen) | pass |
| AC7 | `test_hybrid_search.py` (OR full text, hostile input, all-stopword query) | pass |
| AC8 | `unit/test_fusion.py` (8) | pass |
| AC9 | `test_retriever.py` (5, fake reranker on/off); `test_real_model.py` ran in CI (2 passed, `REQUIRE_REAL_MODEL=1`) | pass |
| AC10 | `unit/test_spike.py::test_spike_off_imports_no_heavy_modules` (`HEAVY_MODULES` includes fastembed, onnxruntime, `langchain_groq`, `langchain_google_genai`) | pass |
| AC11 | `unit/test_golden_set.py` (8) | pass |
| AC12 | Local eval run at HEAD (exit 0, every metric with `n`, sweep tables, JSON written, leak 0); `unit/test_eval_offline.py` (socket patched, LLM factory raises) | pass |
| AC13 | `unit/test_eval_cli.py` (CI=true → 2, builds nothing), `unit/test_eval_metrics.py` (19) | pass |
| AC14 | CI job summary has the eval table (run 51450377519); `docs/eval/results/2026-12-23-97a1b97.json` (`suite: deterministic`) committed; `docs/eval/README.md` M3 rows (`retrieval@v1`, `retrieval@v2`) | pass |
| AC15 | `unit/test_llm_factory.py` (12: chain shape, `max_retries == 0`, `max_tokens`, `reasoning_effort`, Gemini last, no `langchain` in `uv.lock`) | pass |
| AC16 | `integration/test_llm_chain.py` (7) | pass |
| AC16b | `unit/test_stream_answer.py`, `test_answer_turn.py` (reasoning never streamed or saved), `unit/test_prompt.py` (prompt cap, history trimmed first) | pass |
| AC17 | `test_chat_api.py` (no `GROQ_API_KEY` → 503, factory spy not called) | pass |
| AC18 | `integration/test_budget.py` (17: refused row, request cap, 20 concurrent → 10) | pass |
| AC19 | `integration/test_budget.py` (reported usage, no-usage estimate, raise/aclose/cancel restore `tokens_reserved`) | pass |
| AC20 | `test_chat_api.py` (full pools → 429 `budget_exhausted`, `Retry-After` to UTC midnight, no row) | pass |
| AC21 | `integration/test_llm_calls.py` | pass |
| AC22 | `test_cleanup.py` (prune old windows, keep today's) | pass |
| AC23 | `unit/test_prompt.py` (11), `test_answer_turn.py` (retriever spy got only the latest message) | pass |
| AC24 | `unit/test_citations.py` (9; includes `【n】`, `［n］`, ranges `[1-3]`, `[3-1]`, `[2-2]`) | pass |
| AC25 | `integration/test_abstain.py` (3); `unit/test_eval_metrics.py::test_pick_threshold_*` (4); committed JSON records scorer + model IDs per threshold | pass |
| AC26 | `test_answer_turn.py` (`[7]` → `citation_check`, abstain text saved) | pass |
| AC27 | `test_answer_turn.py` (saved text, one citation, `latency_ms`, user message first) | pass |
| AC28 | `docs/eval/results/2026-12-23-ef6caf2-llm.json` (`suite: llm`, local run); ADR-0007 Revised 2026-12-22: 755.5 tokens per answer call (n=2) → ~80 turns per Groq model, ~640 a day with Gemini; `.env.example` names the Groq limits page, AI Studio and "our own cap" | pass (sample small, n=2; ADR says M7 re-measures) |
| AC29 | `test_chat_api.py` (201 + starter questions, forged body ignored, 403/401/403) | pass |
| AC30 | `test_chat_api.py` (cross-customer and cross-tenant 404 with no rows or model call, 422, CSRF 403, admin 403) | pass |
| AC31 | `test_chat_api.py` (event orders: answer, abstain, `[7]` → one `replace`, mid-turn budget → one `error`) | pass |
| AC32 | `test_chat_api.py` (Planloom question as Veloura, no Planloom citation, recorded in `LeakCounter`); CI leak count 0 | pass |
| AC33 | `integration/test_chat_limits.py` (6); defaults 10/20 in `unit/test_config.py` | pass |
| AC34 | `test_answer_turn.py` (aclose, cancelled task, task-group cancel: no assistant message, reservation restored) | pass |
| AC35 | `integration/test_login_limit.py` (4) | pass |
| AC36 | `unit/test_seed_data.py`, `integration/test_seeder.py` (reseed stable), `test_chat_api.py` (≤3 suggestions, `human_offer` only when abstained) | pass |
| AC37 | Vitest: `ChatPage.test.tsx`, `lib/sse.test.ts`, `LoginPage.test.tsx`, `OrdersPage.test.tsx` (80 tests pass) | pass |
| AC38 | Manual, 2026-12-24, real Groq key, uvicorn + `npm run dev`. Via curl through the Vite proxy: the returns question streamed 24 `token` events over 8.5 s (first token +0 s, last +8.5 s), then 2 `citation` ("Returns and refunds"), `suggestions` (`human_offer` null), `done` (`abstained` false). In Chrome: demo customer → orders page link "Ask a question about returns, delivery or sizing" → `/app/chat` with 4 starter buttons; "Checking sources..." showed while streaming; the answer ended with chips "[1] Returns and refunds", "[2] Returns and refunds". "Do you price-match Nike?" showed the abstain text ("Veloura Outfitters' documents"), `done` reason `low_score`, and "Talk to a person" revealed "You can reach a person at help@veloura.example." | pass |
| AC39 | `unit/test_config.py` (every setting in `.env.example`); wheels OK ×3; `uv.lock` has `sse-starlette`, no `name = "langchain"` or `langfuse` | pass |
| AC40 | Roadmap M3 has the differences table, Langfuse listed only as deferred and placed under M7 (line 201), the quarantine test moved to M6, the spike module kept until M9; architecture §1/§2/Flow 2 ("linear handler")/§6 (`replace`); eval plan Revised 2026-12-22; ADR-0007/0008/0010/0014/0018/0019 Revised lines; resume map M3 paths; README and CLAUDE.md eval commands and Current state | pass |
| AC41 | `tasks.md` Red tasks T3, T6, T10, T26, T30, T33, T37, T41 come before their code; CI leak count 0 in 164 probes (main: 112); `bash scripts/check.sh` exit 0 | pass |

## Problems

1. `docs/specs/04-m3-rag-chat/tasks.md:113`: T46 is unticked. Its browser half is now done (AC38 above), so it can be ticked. Not blocking.
2. `docs/specs/04-m3-rag-chat/tasks.md:120`: T48 is unticked. The CI evidence is now recorded here (run 51450377519: every job green, eval table, real-model test ran, leaks 0 in 164 probes > 112). It can be ticked. Not blocking.
3. HEAD `9faa5cc` is one commit ahead of `origin/feat/04-m3-rag-chat` and has no CI run. It touches `eval/metrics.py` and `backend/tests/unit/test_config.py`. The local `check.sh` and the local deterministic eval pass at HEAD, so CI should pass on the next push. Not blocking.
4. Informational: local rerank latency in the HEAD eval was p50 910 / p95 977 ms, against 334 / 376 ms in CI and 475 / 656 ms in the committed baseline. The run came right after a 46-minute test run on the laptop, so this is probably CPU load, not a regression. ADR-0010's figures come from the committed JSON.
5. Regressions: none. On main, CI had 708 passed and 2 skipped. On the branch it has 1172 passed and the same 2 Render skips. No new skips hide gaps: the local-only skips are the CI-only superuser tests, which ran in CI.
