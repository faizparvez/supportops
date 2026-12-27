# ADR-0012: Own authentication with argon2 + JWT in an httpOnly cookie

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (plan 02: one-click customer login creates an ephemeral demo customer; the demo admin cannot upload)
- **Revised:** 2026-12-27 (spec 06: the token may carry an optional `demo_customer_id` claim, set only when "Try as admin" is pressed from a demo customer's session. An admin token with the claim ends no later than that customer's account. See "Demo-admin scope" below.)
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

## Demo-admin scope (revised 2026-12-27)

The demo admin is one shared seeded user, but its queue must not show other visitors' refunds. So the session token gains an optional `demo_customer_id` claim, and the decoder requires only `sub`, `tenant_id`, `role`, `jti`, `iat` and `exp`, so older tokens still decode. The claim is set from the visitor's current session cookie and never from the request body. `get_admin_scope` turns it into a scope:

| Admin row `is_demo` | Claim | Customer check | Scope |
| --- | --- | --- | --- |
| false | any (ignored) | none | `tenant`: every approval in the tenant |
| true | none | none | `none`: an empty queue; every decision is 404 |
| true | set | exists in the tenant, `role = customer`, `is_demo`, not expired | `customer`: that customer's approvals only |
| true | set | missing or expired | 401 (session refused) |

The admin token's `exp` is the earliest of the normal lifetime, the admin's expiry and the customer's expiry, so a scope can't outlive the customer it names. Pressing "Try as admin" again from a demo-admin session keeps the claim; `POST /demo/back-to-customer` reissues the customer session (403 without a claim, 401 for an expired customer).

## Revisit when

Real users need self-signup, password reset or SSO.

## Sources

- Library docs, checked at scaffold time: pwdlib, PyJWT.
