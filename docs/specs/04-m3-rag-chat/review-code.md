## Code review: 04-m3-rag-chat
Verdict: APPROVED WITH SUGGESTIONS

Reviewed: `.claude/sdd/tmp/04-m3-rag-chat.diff` (branch `feat/04-m3-rag-chat`, HEAD `d10e954`), against `spec.md`, `design.md`, `validation.md`, `test-report.md`, CLAUDE.md and ADR-0005/0007/0008/0010/0011/0014/0018. No critical or high findings. Every acceptance criterion has code and a test (or a recorded manual check). The findings are error paths that break the "every stream ends with `done` or `error`" contract, one untested error path, and small edge cases.

### Acceptance criteria
| AC | Met? | Code | Test |
|---|---|---|---|
| AC1 | Yes | `migrations/versions/20261221_0004_...py` (4 tables, ENABLE+FORCE RLS, grants without TRUNCATE) | `test_migrations.py`, `test_rls_catalog.py`, `test_rls_raw_sql.py` |
| AC2 | Yes | 0004: composite FKs `fk_messages_conversation`, `fk_conversations_customer`, `fk_llm_calls_conversation`; `tenant_isolation` policies | `test_rls_raw_sql.py`, `test_foreign_keys.py` |
| AC3 | Yes | `ON DELETE CASCADE` users → conversations → messages (cleanup code unchanged) | `test_cleanup.py` |
| AC4 | Yes | `chat/ownership.py` `load_owned_conversation` | `test_ownership.py` |
| AC5 | Yes | n/a (environment check) | `test_pgvector_version.py` |
| AC6 | Yes | `db/repositories/search.py` (`SET LOCAL` x2, tenant + model predicates) | `test_hybrid_search.py` |
| AC7 | Yes | `FULL_TEXT_CANDIDATES` (`plainto_tsquery` & → \| rewrite) | `test_hybrid_search.py` (incl. hostile input) |
| AC8 | Yes | `retrieval/fusion.py` | `unit/test_fusion.py` |
| AC9 | Yes | `retrieval/retriever.py`, `retrieval/reranker.py` | `test_retriever.py`, `test_real_model.py` (CI) |
| AC10 | Yes | lazy imports in `api/chat.py::_stream`, `llm/factory.py`, `reranker.py` | `unit/test_spike.py` |
| AC11 | Yes | `eval/datasets/retrieval.jsonl` | `unit/test_golden_set.py` |
| AC12 | Yes | `eval/deterministic.py` | `unit/test_eval_offline.py`; CI eval step; local run in validation.md |
| AC13 | Yes | `eval/run.py`, `eval/metrics.py` | `unit/test_eval_cli.py`, `unit/test_eval_metrics.py` |
| AC14 | Yes | `.github/workflows/ci.yml` eval step; `docs/eval/results/2026-12-23-97a1b97.json`; `docs/eval/README.md` | CI run 51450377519 (manual evidence) |
| AC15 | Yes | `llm/factory.py::build_answer_models`, `build_chain` | `unit/test_llm_factory.py` |
| AC16 | Yes | `llm/budgeted.py`, `llm/tracker.py`, `llm/factory.py::stream_answer` | `test_llm_chain.py` |
| AC16b | Yes | `chunk.text` only in `stream_answer`; `include_reasoning=False` / `reasoning_format="hidden"`; `chat/prompt.py` trimming | `unit/test_stream_answer.py`, `unit/test_prompt.py`, `test_answer_turn.py` |
| AC17 | Yes | `api/chat.py` key check → 503 | `test_chat_api.py` |
| AC18 | Yes | `ratelimit/counters.py::try_increment`, `llm/budget.py::reserve` | `test_budget.py` |
| AC19 | Yes | `LlmCallTracker.settle` / `release_open` | `test_budget.py` |
| AC20 | Yes | `api/chat.py` `chain_has_room` → 429 + `seconds_until_next_utc_day` | `test_chat_api.py` |
| AC21 | Yes | 0004 `SET NULL (conversation_id)` | `test_llm_calls.py` |
| AC22 | Yes | `demo/cleanup.py::run_cleanup` + `counters.prune` | `test_cleanup.py` |
| AC23 | Yes | `chat/prompt.py::build_prompt`; handler retrieves `request.content` only | `unit/test_prompt.py`, `test_answer_turn.py` |
| AC24 | Yes | `chat/citations.py` | `unit/test_citations.py` |
| AC25 | Yes | `chat/abstain.py::abstain_reason`; `eval/metrics.py::pick_threshold` | `test_abstain.py`, `unit/test_eval_metrics.py` |
| AC26 | Yes | `chat/handler.py` (failed check saves abstain text) | `test_answer_turn.py` |
| AC27 | Yes | `handler.py::_save_answer` | `test_answer_turn.py` |
| AC28 | Yes (manual) | ADR-0007 Revised line; `.env.example` sources | validation.md (n=2 sample, noted) |
| AC29 | Yes | `api/chat.py::start_conversation` (Principal only) | `test_chat_api.py` |
| AC30 | Yes | `api/chat.py::send_message` (guard, length) | `test_chat_api.py`, `test_m3_acceptance.py` |
| AC31 | Yes, with gaps (CR1, CR4) | `chat/handler.py`, `chat/events.py` | `test_chat_api.py`, `test_m3_acceptance.py` |
| AC32 | Yes | tenant-scoped retrieval + label map | `test_chat_api.py` (LeakCounter) |
| AC33 | Yes | `ratelimit/limits.py::count_chat_message` | `test_chat_limits.py` |
| AC34 | Yes | shielded `finally` in `handler.py` and `factory.py::stream_answer` | `test_answer_turn.py` (aclose, task cancel, anyio scope cancel) |
| AC35 | Yes | `api/auth.py::login` + `limits.reserve_login_attempt` / `give_back_login_attempt` | `test_login_limit.py`, `test_m3_acceptance.py` |
| AC36 | Yes | `seed/data.py`, `seed/seeder.py`, `handler.py::_finish` | `test_seeder.py`, `test_seed_data.py`, `test_chat_api.py` |
| AC37 | Yes | `ChatPage.tsx`, `MessageBubble.tsx`, `lib/sse.ts`, `api/chat.ts`, `lib/errors.ts` | `ChatPage.test.tsx`, `ChatPage.acceptance.test.tsx`, `sse.test.ts`, `LoginPage.test.tsx` |
| AC38 | Yes (manual) | n/a | validation.md, 2026-12-24 |
| AC39 | Yes | `config.py`, `.env.example`, `pyproject.toml`/`uv.lock` | `unit/test_config.py`, `check_wheels.sh` |
| AC40 | Yes (manual) | docs listed in R52 | validation.md |
| AC41 | Yes | tasks.md order; leak probes 164 > 112 | CI run 51450377519 |

### Findings
| ID | Severity | File:line | Finding | Why it matters | Fix |
|---|---|---|---|---|---|
| CR1 | medium | `backend/src/supportops/chat/handler.py:152-162`; `backend/src/supportops/llm/factory.py:132` | The streaming block catches only `BudgetExhausted` and `ProviderError`. Two failures get past both. First, `services.answer_chain()` is evaluated in the handler before `stream_answer` runs, and it builds the real models on the first turn, so an import or constructor error (for example a rejected Gemini parameter) is raised straight out of the handler. Second, `tracker.record("ok")` sits outside `stream_answer`'s inner `try`, so a database error while writing the `ok` row is also raised. In both cases `answer_turn` raises and sse-starlette cuts the stream without an `error` event. | R41 says every stream ends with exactly one `done` or `error`. In the second case the customer has already seen the whole answer streamed, but no assistant message is saved and the SPA shows the generic "cut off" error under a complete-looking answer. The `answer_chain` builder is `@cache`d only on success, so a broken builder fails the same way on every turn. | After the two specific `except` clauses, add `except Exception: logger.exception(...); yield _error("internal"); return`. Build the chain (`services.answer_chain()`) inside that `try`. Add a test: a `ChatServices` whose `answer_chain` raises gives exactly one `error` event with code `internal`, and the last event is that `error`. |
| CR2 | medium | `backend/src/supportops/chat/handler.py:109-112, 124-127, 174-177` | The `internal` error path has no test. `grep internal backend/tests` finds only the event-serialisation unit test. Nothing checks that a retrieval failure (or a failed save) yields `error(internal)`, keeps the user message and writes no assistant message, as the design's Error handling table says. | This path is the one most likely to run in production (model load failure, Neon cold start, a database blip). Without a test, a refactor that swallows the exception or yields `done` would go unnoticed. | Add a test in `test_answer_turn.py` with `FakeEmbedder(error=RuntimeError(...))` (it already exists, see `test_worker_leases.py`). Assert the events are `[error(internal)]`, the message text is the fixed one, the `user` row exists, no `assistant` row exists, and no model was called. |
| CR3 | low | `backend/src/supportops/llm/tracker.py:126-131` | `settle()` removes the reservation from `_open` before `budget.settle` writes to the database. If that write fails, `release_open()` no longer sees the reservation, so about 3.8K tokens stay reserved in the pool for the rest of the UTC day. The exception then comes after the last chunk, so the turn ends as `provider_error` even though the answer streamed completely. | A small budget leak and a misleading error. The same pattern is correct in `release()` only because that function has nothing after the removal that can fail. | Remove the reservation from `_open` only after `budget.settle` succeeds (or remove it in a `try`/`else`), so the shielded `release_open()` still gives it back. |
| CR4 | low | `backend/src/supportops/chat/handler.py:186-192` | If the model streams no text at all, `answer` is `""` and the check fails, so the stream is `replace → suggestions → done` with no `token` before it. The design's Risks section names the likely cause: reasoning tokens use up `max_tokens` (`finish_reason="length"`). R41 says `replace` is sent only after tokens were streamed. | This is the "empty after processing" case. The SPA copes, because `replace` just sets the text. But the order contract in R41/AC31 doesn't hold, and `--suite llm` can't tell "no text" apart from "bad citation". | When `pieces` is empty, send the abstain text as one `token`, as the pre-LLM abstain path does. Also consider a separate reason (or a log line) for an empty answer. Add a test with a fake model that streams nothing. |
| CR5 | low | `backend/src/supportops/chat/handler.py:218` | `_finish` runs `[str(q) for q in tenant_settings.get(STARTER_QUESTIONS, [])]` with no type check. The route already has a sanitising helper, `api/chat.py::starter_questions` (line 85), which skips non-lists and non-strings. | `tenants.settings` is jsonb, and every tenant can read it. A string value would produce one-character suggestion buttons, and a dict would produce its keys. The two endpoints would also disagree about the same setting. | Reuse `starter_questions()` (move it next to `STARTER_QUESTIONS` in `demo/constants.py` or `chat/abstain.py`) in both places. |
| CR6 | low | `frontend/src/pages/ChatPage.tsx:138` | "Try again" sends `turn.question` again as a new message. When the server has already started the turn, R37 means the user row was saved before the error, so a retry leaves the question twice in `messages`. The next turn's history (`recent_messages(limit=4)`) then holds two identical user messages with no assistant reply between them, and one of the 4 history slots is wasted. | Prompt history gets worse after any transient error. It also counts against the per-IP limit twice, which R40 allows. | Accept this and document it, or have the server skip the duplicate. One option: in `answer_turn`, don't save a new user row when the newest history message is the same user text with no assistant reply after it. Not blocking for M3. |
| CR7 | low | `frontend/src/pages/ChatPage.tsx:65`; `backend/src/supportops/api/chat.py:612-614` | Every visit to `/app/chat` creates a new conversation, and conversations are never reused. With D4's cap (`CHAT_MAX_CONVERSATIONS_PER_CUSTOMER=20`), a demo customer who opens the chat page 20 times in 24 h gets 429 "Too many conversations". The SPA shows that only as the generic "Something went wrong". | A dead end in the core demo flow, with no explanation for the visitor. It also leaves empty conversations behind. | Either have the SPA reuse the newest conversation when it has no messages (or store its ID in `sessionStorage`), or map the 429 on `POST /conversations` to a readable message. |
| CR8 | low | `docs/specs/04-m3-rag-chat/test-report.md:28`, `validation.md:4` | The last CI run (51450377519) is on `6a2a9d3`. The new acceptance tests (`test_m3_acceptance.py`, `test_m3_repo_acceptance.py`, `ChatPage.acceptance.test.tsx`) and the `d10e954` test changes have never run in CI, and the backend suite has not finished as one process locally. | The local run was split into batches by hand, so a test that depends on the state another test leaves (`rate_counters` or the ordering of a shared fixture) could pass locally and fail in CI. | Push and confirm the CI run is green before `/ship-feature`. |

### Done well
- **Cleanup survives a disconnect.** The shielded cleanup in `stream_answer` and `answer_turn` (`anyio.CancelScope(shield=True)`) handles the way sse-starlette really cancels a stream. `test_an_anyio_cancel_scope_restores_tokens_and_writes_the_error_row` reproduces that cancellation and fails without the shield. That kind of test is what catches budget leaks on disconnect.
- **A database error is not reported as an empty budget.** `LlmCallTracker.all_pools_full` keeps "every pool was full" separate from "the database failed while reserving", so the customer isn't told the budget is empty when it isn't. A test covers it (`test_a_database_error_while_reserving_is_provider_error_not_budget_exhausted`).
- **The limit upsert is explained and checked.** `try_increment` is one readable atomic upsert. The insert branch skips the `WHERE`, so a first use that is already over a limit is refused in Python before the statement runs. That gap is easy to miss, and the code handles it and explains why in a docstring.
- **The ownership check is enforced by a type.** `answer_turn` accepts only `OwnedConversation`, which only `load_owned_conversation` creates, so a caller can't skip ADR-0011's check. `test_refusals_follow_the_spec_order_and_never_count_against_the_ip_limit` pins the R39 check order end to end.

## Recheck 2026-12-24
Verdict: APPROVED WITH SUGGESTIONS

Scope: CR1, CR2 and SR1 (`review-security.md`), checked against the uncommitted working tree (`chat/handler.py`, `chat/prompt.py`, `tests/integration/test_answer_turn.py`, `tests/unit/test_prompt.py`). No new critical or high findings.

| ID | Status | Evidence |
|---|---|---|
| CR1 | Fixed | `handler.py:151-168`: `services.answer_chain()` is now evaluated inside the `try`, and a final `except Exception` logs and yields `_error("internal")` after the `BudgetExhausted`/`ProviderError` clauses. Cancellation and `GeneratorExit` are `BaseException`, so the shielded `finally` cleanup still runs as before. A failed `ok` row write after a fully streamed answer now ends with `error(internal)`. Nothing saves the assistant message, which matches the design's error table. |
| CR2 | Fixed for the model-call path (low residual, CR9) | `test_answer_turn.py:343-368` is parametrised over a broken chain builder and a failing `ok` row write. It asserts that the only non-token event is `error(internal)` with the fixed text, that this is the last event, that there is no `done`, that the saved roles are exactly `["user"]`, and that `tokens_reserved == 0`. It would fail without CR1's clause. |
| SR1 | Fixed | `prompt.py:64` escapes the question, and `prompt.py:68` escapes history content. The history token estimates (`:91`, `:102`) are measured on the escaped text, so trimming stays consistent. `test_prompt.py:95-106` (a question containing `</context>` and a fake `[1]` passage leaves exactly one real fence) and the snapshot `test_prompt.py:109-123` (hostile history and question) cover it. |

### New findings
| ID | Severity | File:line | Finding | Why it matters | Fix |
|---|---|---|---|---|---|
| CR9 | low | `backend/src/supportops/chat/handler.py:109-112, 124-127, 180-183` | The three other `internal` branches still have no test: retrieval failure before the model call, a failed abstention save, and a failed answer save. The original CR2 asked specifically for the retrieval case, with "no model was called". | The new test protects the pattern once. A refactor of the pre-model block (the branch that runs on a Neon cold start or a model-load failure) could still yield `done`, or call the model after a failed retrieval, without any test failing. | Add one parametrised case with `FakeEmbedder(error=RuntimeError(...))`. Assert `[error(internal)]`, roles `["user"]` and `model.calls == 0`. |
| CR10 | low | `backend/tests/integration/test_answer_turn.py:367-368` | `row is None or row.tokens_reserved == 0` accepts "no row" for both cases. In the `_broken_ok_row` case a reservation must exist, so `None` would mean the call never happened. | This is a weaker check than it looks for the case where the release really matters. | Assert `row is None` for the builder case and `row.tokens_reserved == 0 and row.count == 1` for the ok-row case, for example by adding the expected value to the parametrisation. |

## Recheck 2026-12-24 (2)
Verdict: APPROVED

Scope: CR9 and CR10, checked against the uncommitted `backend/tests/integration/test_answer_turn.py`. No production code changed. No new critical or high findings.

| ID | Status | Evidence |
|---|---|---|
| CR9 | Fixed | All three `internal` branches in `handler.py` now have a test. Retrieval failure (`handler.py:109-112`): `test_answer_turn.py:387-407` uses `FakeEmbedder(error=...)` and asserts `events == [INTERNAL]`, `embedder.calls == 1` (so it failed inside retrieval, not earlier), the "before the model call" log line, `model.calls == 0`, roles `["user"]` and no `llm_calls` row. Failed abstention save (`:122-127`): `:441-461` forces abstention with `FakeReranker(default=-5.0)` and asserts exactly `[INTERNAL]`, which also pins that the abstain token is sent only after the save, plus `model.calls == 0` and no `llm_calls` row. Failed answer save (`:180-183`): `:415-437` asserts `[Token, Token, Error(internal)]`, no assistant message, and one `ok` row (the model call itself succeeded). Each test would fail if its branch yielded `done`, called the model, or swallowed the error. |
| CR10 | Fixed (by replacement) | The weak `row is None or ...` check is gone from the parametrised test (`:346-369`). This is correct: in the `_broken_ok_row` case `BudgetedModel` has already settled the reservation before `record("ok")` runs (`llm/budgeted.py:56`, `llm/factory.py:132`), so there was never an open reservation to release there. The new `test_a_failure_mid_stream_gives_the_reserved_tokens_back` (`:474-508`) tests the case where a reservation really is open. It reads the counter at the first token and asserts `reserved_during > reserved_before`, so the hold is proven to exist. It then asserts `tokens_reserved` returns to the baseline, `tokens_used == 0`, `provider_error` is the last event, roles are `["user"]` and there is one `error` row. Without the release in `budgeted.py:52-54`, it would fail. |

### New findings
| ID | Severity | File:line | Finding | Why it matters | Fix |
|---|---|---|---|---|---|
| CR11 | low | `backend/tests/integration/test_answer_turn.py:346-369` | The `_broken_ok_row` case no longer checks the counter at all. Its useful assertion would be that the settle still holds when the `ok` row write fails (`tokens_reserved == 0`, `tokens_used > 0`). | If someone moved `record("ok")` before the settle, a failed row write could leave tokens reserved, and no test would notice. This is unlikely and does not block shipping. | Optionally, for the ok-row case only, assert `counter(owner_conn).tokens_reserved == 0 and tokens_used > 0`. |
