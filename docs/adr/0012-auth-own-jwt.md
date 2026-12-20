# ADR-0012: Own authentication with argon2 + JWT in an httpOnly cookie

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (plan 02: one-click customer login creates an ephemeral demo customer; the demo admin cannot upload)
- **Revised:** 2026-12-20 (M1: the cookie settings are superseded by ADR-0024: same-origin SPA, `SameSite=Lax`, and a CSRF token bound to the session.)

## Context

The brief requires:

- admin and customer roles
- strict separation between companies
- a public demo with one-click login

Every request must carry a trusted `tenant_id`, `user_id` and `role`. SSO and enterprise features are out of scope.

## Options considered

1. **Own auth.** `pwdlib` with argon2 for password hashing, and a short-lived JWT signed with HS256 by PyJWT, holding `sub`, `tenant_id`, `role` and `exp`. Sent as an httpOnly, Secure cookie.
2. **Hosted auth (Clerk, Supabase Auth).** Less code, but a vendor dependency, and tenant claims are mapped indirectly.

## Decision

Use **our own auth**:

- A FastAPI dependency decodes the cookie and yields a `Principal(tenant_id, user_id, role)`.
- Role checks are dependencies on the admin routes.
- **One-click demo login** (revised):
  - **Customer:** each click creates an **ephemeral demo customer** in Veloura (`is_demo = true`, `expires_at = now() + 24h`) with **its own copy of the sample orders** (dates relative to now), then issues its token. Visitors never share orders, conversations, refunds or tickets. A periodic job deletes expired demo users and everything they own, including their checkpoints. Creation is capped per IP.
  - **Admin:** a seeded Veloura demo admin with `can_upload = false`. Upload routes check the flag in code and return 403; the demo admin can still approve or reject refunds.
  - Both have tight rate limits (ADR-0018). Isolation tests cover two demo customers, the upload refusal and TTL cleanup (ADR-0013, `docs/01-architecture.md` §4.3).
- Cookie settings must work cross-origin with the SPA (ADR-0003): `SameSite=None; Secure` plus a CSRF token on state-changing requests.

## Consequences and tradeoffs

- We own the security details: secret rotation, expiry, CSRF. That is more to test, but explainable.
- No password-reset or email flows in v1, because demo users are seeded.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open-source libraries. |
| CPU / Windows laptop | Negligible. |
| Hiring signal | Shows an understanding of authN vs authZ and claims. |
| Explainable | Every line is ours. |

## Revisit when

Real users need self-signup, password reset or SSO.

## Sources

- Library docs, checked at scaffold time: pwdlib, PyJWT.
