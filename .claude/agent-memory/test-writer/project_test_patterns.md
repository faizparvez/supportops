---
name: project-test-patterns
description: SupportOps test layout, fixtures and patterns that work (spike fakes, lifespan client, bash-script tests, doc checks) and which files cover spec 01
metadata:
  type: project
---

Patterns used for spec 01 (M0b) acceptance tests, written 2026-12-19:

- Tests live in `backend/tests/unit/` (no `__init__.py`, so fixtures are not importable across test modules; copy small fixtures). Only marker allowed: `integration` (`--strict-markers`, can't add markers without editing pyproject).
- Spike tests: monkeypatch every function on `supportops.spike.steps` with recording fakes, set `runner.SETTLE_SECONDS = 0`, run `app.router.lifespan_context(app)` + httpx `ASGITransport` (ASGITransport skips lifespan). Override `health.get_db_check` to fake DB.
- Build `Settings(_env_file=None, ...)` explicitly so a dev `.env` can't change results; delenv SPIKE_* vars in an autouse fixture.
- "No heavy import" check must run in a subprocess (`cwd=tmp_path`, no `.env`).
- Bash scripts (`scripts/measure_*.sh`, `smoke_container.sh`) are testable with a local `ThreadingHTTPServer` fake and a stub `docker` on PATH; find Git Bash on Windows, avoid System32 (WSL) bash; skip if no bash/curl.
- Doc/config checks (ADR-0023, ci.yml, Dockerfile, .dockerignore, render.yaml) are plain-text regex tests; no YAML lib (avoid new deps). Post-merge Render values skip while ADR says `_pending (T25)_`.
- The agent has no shell in some sessions: tests could not be executed; ruff format may need to be run on new files.

Coverage map (spec 01): `test_m0b_spike_acceptance.py`, `test_m0b_health_acceptance.py`, `test_m0b_repo_acceptance.py`, `test_m0b_scripts_acceptance.py`, plus build-time `test_spike.py`, `test_config.py`, `test_health.py`, `test_spike_memory.py`, `test_render_yaml.py`, `test_engine.py`.

**Why:** reuse next time a feature touches the spike, deploy config or scripts.
**How to apply:** start from these fixtures; keep expected values from spec/design, not source.
