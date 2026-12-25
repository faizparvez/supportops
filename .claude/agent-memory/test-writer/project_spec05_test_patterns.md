---
name: spec05-test-patterns
description: Spec 05 (Azure VM deploy) test file map, gap-file approach, Dockerfile/Caddyfile/runbook text-check helpers, check_spa_base.sh bash test
metadata:
  type: project
---

Spec 05 (Azure VM deploy) coverage, written 2026-12-25:

- Build-time files: `test_spa.py` (AC4-AC8), `test_deploy_script.py` (AC14, AC17, AC18, AC20 prune; stub docker/curl on PATH), `test_azure_deploy_repo_acceptance.py` (AC13, AC15, AC16, AC21 static, AC25-AC27, AC29), m0b dockerignore params (AC2). AC1, AC3 and AC9 also run as CI image/frontend job steps (`scripts/check_compose.sh`, `scripts/check_spa_base.sh`).
- My gap file: `backend/tests/unit/test_azure_deploy_gap_acceptance.py`: Dockerfile stage split (spa stage npm ci/build, only dist copied outside /app, SPA_DIR matches, no HEALTHCHECK), vite `base: '/app/'`, check_spa_base.sh run via `support.bash.find_bash` on a tmp dist (pass `dist.as_posix()`), Caddy pinned tag, Caddyfile directive checks with comments stripped, forged XFF hashing via `Settings.model_construct` + `hashed_client_ip`, app.env.example R13 values, R22 Render/stand-in wording, runbook R23 content.
- Live-VM / after-merge ACs (AC10-12, AC19-24, AC28, AC30 evidence) are manual: tasks.md T22, T23, T23b. Only runbook text supporting them is tested.
- User wanted: unit only, no duplication of /build tests, list existing coverage per AC. No shell tool in that session: tests were not run.

**Why:** next feature touching deploy/runbook can reuse these helpers and avoid duplicates.
**How to apply:** check this map before adding deploy tests; extend the gap file rather than a new one.
