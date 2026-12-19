Verdict: APPROVED WITH SUGGESTIONS
Reviewed-hash: bf6640fb502a7c198894e88a55728ddeb6f717e8
Date: 2026-12-19

Counts: critical 0, high 0, medium 5, low 12 (code 2M/4L, security 0M/3L, quality 3M/5L).

## Must fix (critical and high)
- None.

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)

## Follow-ups
- [ ] SR2 low: pin CI actions and base images by SHA/digest. Deferred to the Node 20 chore PR.
- [ ] QR3 medium: one way to reach settings (`/spike` reads `app.state` with `getattr`). Deferred to M1.
- QR1 medium: `run_spike` refactor skipped on purpose: `supportops.spike` is a temporary module.
- [ ] CR7 low `main.py:37`: shutdown guard catches only `ArgumentError` (a non-numeric port still breaks shutdown). Fix with the M1 settings cleanup.
- [ ] CR8 low `scripts/smoke_container.sh:157-162`: no stub-docker test for the CR2 fix; a late OOM kill shows as "measure_rss.sh failed". Fix with the M1 settings cleanup.

## Fixed after review (recheck 2026-12-19, code-reviewer)
- [x] CR1 medium `spike/runner.py:135` malformed DATABASE_URL is now the db step's error; /health and shutdown guarded
- [x] CR2 medium `scripts/smoke_container.sh:155-159` report-only mode always exits 0 after a row
- [x] SR1 low `Dockerfile:53-54` code and models root-owned, read-only to UID 10001
- [x] SR3 low `render.yaml:18-19` no localhost CORS outside development (startup check)
- [x] CR9 low `design.md:332` render.yaml example no longer lists a localhost CORS origin
- CR7, CR8 (low): moved to Follow-ups
