# ADR-0022: GitHub Actions CI with a pgvector service container

- **Status:** Accepted. Public GitHub repo confirmed by the author 2026-11-28.
- **Date:** 2026-11-28
- **Revised:** 2026-12-25 (spec 05: the host is an `amd64` Azure VM (ADR-0025), so the planned `arm64` build is dropped; the CI `deploy` job sends the SHA to the VM over SSH instead of calling a Render hook.)
- **Revised:** 2026-12-15 (M0b: the image check is a `linux/amd64` build plus a container smoke test under a 512 MiB cap; `arm64` is added only with an Oracle switch, ADR-0023.)

## Context

The brief says evaluation is "run whenever something changes, so … regressions are caught". The tenant-isolation test must run automatically. CI must be free.

## Options considered

1. **GitHub Actions.** Unlimited minutes on public repos, Linux runners with Docker service containers.
2. **Local pre-commit hooks only.** Free, but no enforcement on PRs and no clean environment.

## Decision

Use **GitHub Actions**:

- **On every PR and push:**
  - backend lint (ruff) and types (mypy)
  - unit tests
  - integration and **isolation** tests against a `pgvector/pgvector:pg17` service container
  - the deterministic eval smoke run (ADR-0020)
  - frontend lint, types and Vitest
  - a `linux/amd64` image build and container smoke tests, no swap: a 2g gating smoke (reranker on) + 512m report-only smokes (reranker on and off); no `arm64` build, because the host is an `amd64` Azure VM (ADR-0025)
- **Manual or nightly:** the full LLM-judged eval, using repository secrets for LLM keys.
- uv dependency caching keeps runs fast.

## Consequences and tradeoffs

- On a private repo the free plan gives 2,000 minutes a month, which still fits if the LLM eval stays manual.
- CI runs on Linux while dev is Windows, which catches platform assumptions early.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Public-repo Actions. |
| CPU / Windows laptop | Offloads the heavy runs. |
| Hiring signal | Visible green CI with eval numbers. |
| Explainable | Readable YAML workflows. |

## Revisit when

Minutes run short (private repo), or eval time grows significantly.

## Sources

- GitHub Actions billing documentation (checked at setup).
