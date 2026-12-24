# ADR-0018: Postgres-backed rate limits and a token-based daily LLM budget

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: the daily budget is now token-based and counted per LLM call)
- **Revised:** 2026-12-20 (M1: the per-IP demo-customer cap is counted on `users` rows by a keyed `ip_hash`, not in `rate_counters`, which stays planned for the general limits.)
- **Revised:** 2026-12-22 (M3, spec 04): `rate_counters` is built. M3's scopes: a global daily pool per model (`llm_model_day`: tokens and requests, 0.8 headroom on provider limits), the per-IP chat limit (`chat_ip_hour` 10, `chat_ip_day` 20), and the login limit (`login_ip` 10 and `login_account` 20 failures per 15 minutes, counted before Argon2, a success gives its count back), plus a per-customer cap of 20 conversations counted on `conversations` rows. Request counts are kept on failure: a call that fails after reserving releases its tokens but not its request, because the provider counted it too. There is no per-tenant cap. The per-demo-user and per-minute scopes come with M6's request limits; until then a per-minute 429 is a provider error that falls through the chain.

## Context

The public demo needs strict usage limits. The free LLM quotas (ADR-0007) are shared by every visitor and must not be exhausted by one user or by abuse. **Groq's binding limits are tokens per minute and per day** (e.g. `gpt-oss-120b`: 8K TPM / 200K TPD, to be console-verified), not request counts. One user turn makes several LLM calls: router, answer, and possibly tool-loop calls. Render restarts and sleeps clear in-memory state.

## Options considered

1. **Postgres counters.** Fixed-window counters keyed by `(scope, key, window)` with an atomic `INSERT … ON CONFLICT DO UPDATE`. They survive restarts.
2. **slowapi (in-memory).** Easy, but resets on every restart or sleep, and can't enforce daily token budgets.

## Decision

Use **Postgres counters** with two kinds of limits.

**1. Request limits (abuse control):**
- per IP per minute
- per user per minute
- per tenant per minute

**2. Token budgets (quota protection), counted per LLM call:**
- **Scopes:**
  - per demo user per day
  - global per provider and model per day (against TPD)
  - global per provider and model per minute (against TPM)
- **Reserve, then reconcile, on every call.** Router calls, answer calls and every tool-loop call each count separately. Before each call, the `llm.get_model` wrapper (ADR-0008):
  1. counts prompt tokens locally
  2. adds the call's `max_tokens`
  3. reserves that estimate atomically
  
  If the reservation would cross a limit, the call is refused (or the fallback provider is tried, if it has headroom). After the call, the reservation is replaced with the provider-reported usage. A failed call releases its reservation.
- **Headroom:** new turns are refused once the global daily count reaches ~80% of the provider's TPD. That keeps room for in-flight multi-call turns and for retries.
- Budgets come from the console-verified limits recorded at setup (ADR-0007). They aren't hardcoded.

When a limit is exceeded, the API returns HTTP 429 with `Retry-After`, and the UI shows a friendly message ("the demo's daily AI budget is used up; try again tomorrow").

## Consequences and tradeoffs

- One small write per request, plus two per LLM call. That's fine at demo scale on Neon.
- Local token counts are estimates, since providers tokenize differently. Reconciling against reported usage corrects the counters, and the 80% headroom absorbs the error.
- A turn can be refused midway, for example after the router call. In that case the node returns a polite "budget reached" message instead of a partial answer.
- Fixed windows allow bursts at window edges, which is acceptable.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Inside Neon. |
| CPU / Windows laptop | No Redis. |
| Hiring signal | Token-aware cost control for LLM apps. |
| Explainable | "Reserve before each call, reconcile after; one table, one upsert." |

## Revisit when

Traffic needs sliding windows, or providers change their limit model (e.g. to cost-based quotas).

## Sources

- https://console.groq.com/docs/rate-limits
- https://openrouter.ai/docs/api/reference/limits (quota shape context)
