Result: PASS
Date: 2026-12-27

Scope note: per the author, the full integration suite was NOT run locally. Backend integration evidence is CI run 52104014354 (workflow_dispatch) on commit 5734213, which is the current HEAD (the only working-tree change is the T53/T54 ticks in tasks.md). Evidence below is by test file, taken from that run plus local unit, lint and frontend runs; I did not re-read each test body.

## Checks
| Check | Command | Result |
|---|---|---|
| Lint | `venv/Scripts/python -m ruff check .` | pass: All checks passed |
| Format | `venv/Scripts/python -m ruff format --check .` | pass: 288 files already formatted |
| Types | `venv/Scripts/python -m mypy` | pass: no issues in 115 source files |
| Backend unit tests (local) | `venv/Scripts/python -m pytest -m "not integration"` | pass: 1076 passed, 2 skipped (M0b T25 Render rows, unrelated to this feature), 727 deselected |
| Backend full suite (CI, not local) | CI 52104014354, Backend job | pass: 1803 passed, 2 skipped (the same 2) |
| Deterministic eval (CI) | `eval.run --suite deterministic` in the CI Backend job | pass: 24 scenarios run, intent_accuracy 1.0, trajectory_match 1.0, approval_correctness 1.0 (24/24); categories present: eligible, too_old, final_sale, not_delivered, duplicate, mixed_order, approve, reject, cross_customer, complaint, escalation, other |
| Leak check (CI) | `scripts/check_leaks.py` | pass: Cross-tenant leaks: 0 in 261 probes |
| Frontend lint | `npm run lint` | pass (no output) |
| Frontend types | `npm run typecheck` | pass (no output) |
| Frontend tests | `npm test` | pass locally; CI log: 16 files, 129 tests passed |
| Frontend build | `npm run build` | pass |
| Image job (CI) | CI 52104014354, Image job | pass: build, checks, 2g + 512m smokes; `CHECKPOINT_DATABASE_URL` set in the job environment |
| CI jobs | `gh run view 52104014354` | Frontend, Backend and Image jobs green; Deploy job not run (workflow_dispatch on a feature branch) |

Not run locally: `scripts/check.sh` as a whole, because its pytest step is the full integration suite (excluded by the author). Its other steps ran individually above or in CI. `check_wheels.sh` and `check_spa_base.sh` ran in CI only.

## Acceptance criteria
Integration tests live in `backend/tests/integration/`, unit tests in `backend/tests/unit/`, frontend tests under `frontend/src/`. All were green in CI run 52104014354 (1803 passed).

| AC | Evidence | Result |
|---|---|---|
| AC1 | test_graph_runner.py, existing M3 chat tests (test_chat_api.py, test_answer_turn.py), deterministic retrieval eval, all in CI | proven |
| AC2 | unit test_graph_boundary.py (import and `UUID` signature checks, `delete_threads` grep) | proven |
| AC3 | test_conversation_history.py, test_graph_runner.py (same 404, no new checkpoint row) | proven |
| AC4 | test_conversation_history.py, test_graph_runner.py (recreated app and engine) | proven |
| AC5 | test_graph_routing.py, unit test_graph_state.py | proven |
| AC6 | test_order_tools.py | proven |
| AC7 | test_order_tools.py, test_graph_routing.py (complaint, one ticket, escalated) | proven |
| AC8 | test_order_tools.py (`tool_calls` rows and `tool_call` event) | proven |
| AC9 | test_graph_runner.py, test_order_tools.py, unit test_lock_engine.py, test_migrations.py (role migration expand-only) | proven |
| AC10 | frontend bold.test.tsx, MessageBubble.test.tsx | proven |
| AC11 | test_repository_isolation.py, test_customer_isolation.py | proven |
| AC12 | unit test_refund_policy.py (frozen-clock boundaries, mixed order, final sale) | proven |
| AC13 | test_refund_service.py, test_refund_index.py (direct index hit, concurrency) | proven |
| AC14 | test_refund_graph.py, test_refund_service.py | proven |
| AC15 | test_refund_graph.py, unit test_refund_details.py | proven |
| AC16 | test_conversation_lock.py, test_refund_graph.py (409, no row, no LLM call) | proven |
| AC17 | test_approvals_api.py, test_refund_service.py | proven |
| AC18 | test_approvals_api.py (forced resume failure, retry, opposite decision 409) | proven |
| AC19 | test_approvals_api.py, test_admin_scope.py | proven |
| AC20 | test_approvals_api.py (poll outcome, templates, zero `llm_calls`) | proven |
| AC21 | test_approvals_api.py (full approve scenario ordering) | proven |
| AC22 | test_admin_scope.py, test_demo_login.py | proven |
| AC23 | test_cleanup.py (checkpoints, crash-between-steps) | proven |
| AC24 | frontend ApprovalsQueue.test.tsx, useConversationPoll.test.ts, ChatPage.test.tsx; T53 manual run (author) | proven |
| AC25 | CI deterministic eval: 24 scenarios, approval_correctness 1.0, all categories present; unit test_eval_offline.py and test_eval_cli.py for the zero-provider-call patch | proven |
| AC26 | `bash scripts/check.sh` equivalent: every step green in CI; `docs/01-architecture.md:257` rule 5 reads "no `requested`, `approved` or `executed` refund exists ... except this conversation's own `requested` refund (replay)" | proven |
| AC27 | test_checkpoint_setup.py (versions, app-role grants, pool settings) | proven |
| AC28 | test_graph_routing.py, test_order_tools.py (`other` reply, no ticket; complaint, human, yes-after-offer each one ticket) | proven |
| AC29 | test_refund_service.py, test_refund_index.py | proven |
| AC30 | test_approvals_api.py, test_conversation_lock.py, unit test_lock_engine.py | proven |
| AC31 | test_migrations.py (0005 and 0006 scope, downgrade) | proven |
| AC32 | frontend ChatPage.test.tsx, ChatPage.acceptance.test.tsx, test_conversation_history.py; T53 manual run (author) | proven |
| AC33 | `docs/runbook-azure-vm.md:426` "Migrations before merge" lists 0005, 0006 and `graph.setup`, with the upgrade re-run note; `CHECKPOINT_DATABASE_URL` in `.env.example:138` and `deploy/app.env.example:20` | proven (docs). T58, the production run, is still open |
| AC34 | test_refund_service.py, unit test_refund_policy.py | proven |
| AC35 | test_refund_graph.py, test_approvals_api.py | proven |
| AC36 | test_graph_runner.py | proven |
| AC37 | frontend ApprovalsQueue.test.tsx, ChatPage.test.tsx; test_approvals_api.py (422 over 500 chars), unit test_refund_details.py | proven |
| AC38 | test_admin_scope.py | proven |
| AC39 | test_conversation_history.py, test_rate_counters.py, unit test_rate_windows.py | proven |
| AC40 | test_order_tools.py, test_refund_service.py | proven |
| AC41 | unit test_graph_prompts.py | proven |

Manual: T53 (refund flow by hand: request, awaiting review, admin approve, outcome in chat, second request refused) passed per the author. I did not repeat it.

## Problems
1. Evidence caveat, not a failure: the integration tests were not re-run locally, so the backend integration results rest on CI run 52104014354. The AC-to-test mapping is by file; I did not confirm each assertion in the test bodies. `/test-feature` should cover that.
2. tasks.md still has T55 to T59 open (this validation, `/test-feature`, `/code-review-feature`, T58 production migrations, `/learn`). These are later-phase tasks, not build tasks. T53 and T54 are ticked in the working tree but uncommitted.
3. The 2 skipped tests (`backend/tests/unit/test_m0b_repo_acceptance.py:466` and `:497`) are M0b T25 Render rows, unrelated to this feature and not hiding gaps.
