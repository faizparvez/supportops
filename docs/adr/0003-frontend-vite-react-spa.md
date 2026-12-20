# ADR-0003: Vite + React + TypeScript single-page app

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-12-20 (M1: ADR-0024 makes the SPA same-origin, served by FastAPI at launch. The Cloudflare Pages and cross-origin lines below no longer apply.)

## Context

The project needs two user interfaces:

- a customer chat with streaming responses and suggested-question buttons
- an admin dashboard for documents, conversations, the tool-call log, the approvals queue, and cost and latency

The original leaning was Next.js. The project's hiring value is in the AI backend, and the laptop's RAM is limited (16 GB shared with everything else).

## Options considered

1. **Vite + React + TypeScript SPA.** Static build, hostable for free anywhere. It talks directly to FastAPI over SSE. Light dev server, and nothing server-side to explain.
2. **Next.js App Router.** More front-end signal. But `next dev` uses ~1-1.5 GB of RAM, and it adds server components, route handlers and Vercel function limits to the design.

## Decision

Use a **Vite + React + TypeScript SPA** with:

- Tailwind CSS + shadcn/ui for components
- TanStack Query for server state
- React Router for routing

The SPA calls the FastAPI backend directly; there is no backend-for-frontend layer. Hosting: Cloudflare Pages (ADR-0023).

## Consequences and tradeoffs

- No server-side rendering. That's fine: there are no SEO needs for a logged-in app.
- Cross-origin setup is needed: CORS on FastAPI plus cookie settings (`SameSite`, `Secure`) for the auth cookie (ADR-0012).
- Less front-end framework signal than Next.js. That's accepted.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Static hosting on free tiers. |
| CPU / Windows laptop | Vite dev server is light. |
| Hiring signal | Keeps attention on the AI backend. |
| Explainable | A static app calling a typed API. |

## Revisit when

The project needs SSR or SEO, or server-side rendering of admin data.

## Sources

- https://vercel.com/docs/plans/hobby-plan , https://vercel.com/docs/functions/limitations
