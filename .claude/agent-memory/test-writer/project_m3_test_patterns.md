---
name: project-m3-test-patterns
description: Spec 04 (M3 RAG chat) test helpers, how to drive chat over HTTP with fake models, and the gap files written by /test-feature
metadata:
  type: project
---

Spec 04 gap tests (2026-12-24, not executed by this agent): `integration/test_m3_acceptance.py` (route refusal order R39, 409, mid-stream errors, R24 counter keys, login-limit details), `unit/test_m3_repo_acceptance.py` (committed eval JSONs, eval README rows, ci.yml eval step, uv.lock, ADR Revised lines, roadmap), `frontend/src/pages/ChatPage.acceptance.test.tsx` (404 retry, suggestion click, chips).

- Chat over HTTP: `create_app(settings, chat_services=chat_services(settings, models, pools=...), clock=lambda: NOW)`; `support/chat.py` has `chat_settings`, `chat_pool`, `add_chat_chunks`, `messages_of`, `NOW`/`TODAY`, `TENANT_SETTINGS` (4 starters). Set per-IP chat limits to 1000 unless testing them.
- `support/llms.ScriptedChatModel(pieces, fail_before, fail_after, hang_after, usage, reasoning)` counts `calls`; `llm_call_rows`; `support/sse.parse_sse/names`; `support/counters.read_counter/reset_rate_counters`.
- `two_tenants` TRUNCATEs `rate_counters` too, so counter assertions start from empty.
- Pool with `requests=1` is full after one turn: handy for "limit A before limit B" order tests.
- Login limit: freeze the clock (create_app `clock=` or `dependency_overrides[get_clock]`), spy `supportops.api.auth.verify_password`.
- HTTP disconnect (R42) can't be tested via httpx ASGI; it is covered at `answer_turn` level.
- Owner reads/writes of RLS tables need `set_tenant` (CI's owner is subject to forced RLS).

**Why:** these made the spec-04 acceptance tests short and deterministic.
**How to apply:** reuse for M4+ chat/graph tests. See [[project-m2-test-patterns]], [[project-m1-test-patterns]].
