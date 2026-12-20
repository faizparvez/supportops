# ADR-0024: Same-origin SPA with a SameSite=Lax session cookie and session-bound CSRF tokens

- **Status:** Accepted
- **Date:** 2026-12-20
- **Supersedes:** the cookie section of [ADR-0012](0012-auth-own-jwt.md) (its "Cookie settings must work cross-origin" bullet). The rest of ADR-0012 stands.

## Context

ADR-0012 planned a `SameSite=None; Secure` cookie, because the SPA was going to be served from Cloudflare Pages and call the API on another origin. That design has two problems:

- `SameSite=None` tells the browser to send the session cookie with every cross-site request, so it removes a free layer of CSRF protection.
- Browsers increasingly restrict third-party cookies, so a login that depends on one can fail for some visitors.

The session is a JWT in a cookie, so every state-changing request needs CSRF protection whichever `SameSite` value is used.

## Options considered

1. **Same origin, `SameSite=Lax`.** FastAPI serves the built SPA at launch, and the Vite proxy gives the same shape in development. The cookie is first-party and needs no credentialed CORS.
2. **Cross-origin, `SameSite=None; Secure`** (ADR-0012). The SPA gets a CDN, but the cookie is third-party and CORS must allow credentials.
3. **JWT in `localStorage` with an `Authorization` header.** No CSRF risk, but any script injected into the page can read the token.

For the CSRF token:

1. **Signed double-submit token bound to the session.** Stateless, and a token from one session is useless in another.
2. **Plain double-submit token.** Simpler, but an attacker who can set a cookie (for example from a sibling subdomain) can choose both halves. OWASP advises against it.
3. **Token stored on the server.** Strong, but it needs a session table, which this design avoids.

## Decision

Serve the SPA and the API from **one origin**:

- **Session cookie:** `HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain`, and `Secure` unless `APP_ENV=development`. The JWT never appears in a response body.
- **CSRF:** every `POST`, `PUT`, `PATCH` and `DELETE` needs an `X-CSRF-Token` header equal to the readable `csrf_token` cookie. The token is `<random>.<HMAC-SHA256>`, signed with `JWT_SECRET` over `csrf:<binding>:<random>`. The binding is the session's `jti`, or `anon` before login. Login issues a new token, so one from an earlier session fails.
- **Enforcement:** one app-wide FastAPI dependency, so a new route is protected by default.
- **Development:** the Vite dev server proxies API paths, so the browser uses relative URLs and sees one origin.
- **Launch (M9):** FastAPI serves the built SPA. M1 doesn't include that work.

### Lines this changes in other ADRs

| ADR | Line | Now |
|---|---|---|
| [0003](0003-frontend-vite-react-spa.md) | "Hosting: Cloudflare Pages (ADR-0023)" | FastAPI serves the built SPA |
| [0003](0003-frontend-vite-react-spa.md) | "Cross-origin setup is needed: CORS on FastAPI plus cookie settings" | Not needed: the browser sees one origin |
| [0012](0012-auth-own-jwt.md) | "Cookie settings must work cross-origin with the SPA: `SameSite=None; Secure` plus a CSRF token" | `SameSite=Lax`, with the CSRF token defined here |
| [0023](0023-deployment-render-oracle.md) | "SPA on **Cloudflare Pages**", and Cloudflare Pages in its constraints table | One host serves both the API and the SPA |

## Consequences and tradeoffs

- `SameSite=Lax` and the CSRF token are two independent layers. Lax alone isn't enough: it still sends the cookie on top-level `GET` navigation, and "same site" includes sibling subdomains.
- The SPA loses a CDN, and while a free host wakes up the page itself is slow, not just the API. M9 has to handle that.
- The API process serves static files at launch. That is negligible for a demo.
- SPA page URLs must not collide with API paths, so pages live under `/app`.
- Rotating `JWT_SECRET` ends every session and invalidates every CSRF token at once.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | One host instead of two. |
| CPU / Windows laptop | One HMAC per state-changing request. |
| Hiring signal | Shows how `SameSite`, CSRF and XSS relate, and why a token is bound to its session. |
| Explainable | "The browser sees one site, so the cookie can be strict about others." |

## Revisit when

The SPA needs its own CDN or domain, or a third party embeds the chat on its own site.

## Sources

- OWASP, [Cross-Site Request Forgery Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) (signed double-submit cookie).
- MDN, [Set-Cookie: SameSite](https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Set-Cookie#samesitesamesite-value).
