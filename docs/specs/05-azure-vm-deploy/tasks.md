# Tasks 05: Azure VM deploy

- **Spec:** [spec.md](spec.md) · **Design:** [design.md](design.md)
- Tick each box when its Verify passes. `/build` works through these in order.
- Docker is not run on the laptop (the image is built only in CI). A Verify that says "CI" needs the author to push the branch and check the named job. Tasks marked **(author, VM)** are manual steps on the VM that only the author can run.
- `scripts/check.sh` is never run locally in this feature: its full pytest runs against Neon (~48 min and flaky). The local check is the "local suite": `venv/Scripts/python -m pytest -m "not integration"`, `venv/Scripts/python -m ruff check . && venv/Scripts/python -m ruff format --check .`, `venv/Scripts/python -m mypy`, `(cd frontend && npm run lint && npm run typecheck && npm test && npm run build)`, and `bash scripts/check_spa_base.sh frontend/dist`. CI runs the full suite.

## Phase 1: SPA served from the image (R1-R8)
- [x] **T1** Add the `spa_dir: Path | None = None` setting and add `"spa_dir"` to the `empty_is_none` validator list, so a blank `SPA_DIR=` means `None` and not the current directory. Document `SPA_DIR=` (blank) with a comment in `.env.example` — Files: `backend/src/supportops/config.py`, `.env.example` — Serves: R8, R29
  - Verify: `venv/Scripts/python -m pytest -m "not integration"` → all pass, including the existing every-setting-is-in-`.env.example` test; `venv/Scripts/python -m mypy` → no errors
- [x] **T2** Write the failing SPA tests first. The API-must-not-be-masked rule (R5) is security-relevant. Build a temp SPA dir with `index.html`, `favicon.svg` and `assets/app-abc123.js`, then cover the design's AC4-AC8 rows: deep links return the index as `text/html`; the real asset is returned; `/app/assets/missing.js` returns a JSON 404; `HEAD /app/chat` returns 200; `/app/..%2f..%2fpyproject.toml` returns only the index body; `/nope` and `/orders/does-not-exist-route/x` return a JSON 404; `POST /app/chat` returns 405; a test parametrised over every `APIRoute` outside `/app` resolves to the same endpoint with and without `SPA_DIR`; `GET /` and `GET /app` return 307 with `Location` exactly `/app/`; the cache headers are `no-cache` and `immutable`; with `SPA_DIR` unset, blank or missing, the app starts, `/health` returns 200 and `/app/chat` returns 404 — Files: `backend/tests/unit/test_spa.py` — Serves: R4, R5, R6, R7, R8
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_spa.py` → fails, because `supportops.api.spa` doesn't exist yet
- [x] **T3** Implement `api/spa.py` as in the design: `spa_is_built`, `ImmutableStaticFiles`, and `mount_spa`, which registers the assets mount, the `/app` and `/` relative 307 redirects, and the `GET`/`HEAD /app/{path:path}` fallback, which looks the path up in a set of top-level file names read at startup. Call it from `create_app()` after every API router, and log the warning when `SPA_DIR` is set but has no `index.html`. Give each public function a docstring that says why it exists — Files: `backend/src/supportops/api/spa.py`, `backend/src/supportops/main.py` — Serves: R4, R5, R6, R7, R8
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_spa.py` → all pass; `venv/Scripts/python -m ruff check . && venv/Scripts/python -m ruff format --check .` and `venv/Scripts/python -m mypy` → clean
- [x] **T4** Set `base: '/app/'` in Vite and leave the proxy entries alone. Add `scripts/check_spa_base.sh <dist dir>`, which fails if any `src=`/`href=` in `index.html` doesn't start with `/app/`. Call it after the build in `scripts/check.sh` and in the CI `frontend` job — Files: `frontend/vite.config.ts`, `scripts/check_spa_base.sh`, `scripts/check.sh`, `.github/workflows/ci.yml` — Serves: R3
  - Verify: the local suite (see the top of this file; don't run `scripts/check.sh`) → all pass, and `bash scripts/check_spa_base.sh frontend/dist` exits 0 after the build
- [x] **T5** Check that development still works with `base` set: run the API (the uvicorn command in CLAUDE.md) and `(cd frontend && npm run dev)`, open `http://localhost:5173/` and confirm it redirects to `/app/`, then log in with "Try as customer", open orders, and send one chat message that streams — Files: none — Serves: R3
  - Verify: the two run commands from CLAUDE.md → login, orders and a streamed chat answer all work at `http://localhost:5173/app/`
- [x] **T6** Add the `spa` stage (`node:22-bookworm-slim`: `npm ci`, then `npm run build`) to the Dockerfile. Copy `/spa/dist` to `/opt/spa` in the runtime stage and set `ENV SPA_DIR=/opt/spa`. Add no `HEALTHCHECK`. Extend the `.dockerignore` allowlist with the frontend build inputs, then re-exclude `frontend/node_modules`, `frontend/dist` and `**/.env*`. Update `test_dockerfile_uses_python313_base` (builder and runtime are `python:3.13`, `spa` is `node:22-…`) and the dockerignore params (`frontend/src/main.tsx` and `frontend/package-lock.json` in the context; `frontend/node_modules/...`, `frontend/dist/index.html` and `frontend/.env.local` out) — Files: `Dockerfile`, `.dockerignore`, `backend/tests/unit/test_m0b_repo_acceptance.py` — Serves: R1, R2, R8
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_m0b_repo_acceptance.py` → all pass
- [x] **T7** Add the image-job step from AC1: `docker run --rm <image> sh -c 'test ! -d /app/frontend && ! command -v node && test -z "$(find / -name node_modules -type d 2>/dev/null)" && test -f /opt/spa/index.html'` — Files: `.github/workflows/ci.yml` — Serves: R1, R2
  - Verify: mark this task **awaiting CI** and end Phase 1 normally. The CI run in T14b checks it: the `image` job is green, including the new step and the existing 2g gating smoke

## Phase 2: VM deploy files and the deploy script (R9-R14, R17, R18, R20)
- [x] **T8** Move `find_bash` from `test_m0b_scripts_acceptance.py` to `backend/tests/support/bash.py` and import it from there — Files: `backend/tests/support/bash.py`, `backend/tests/unit/test_m0b_scripts_acceptance.py` — Serves: R14, R17, R18 (shared harness)
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_m0b_scripts_acceptance.py` → same pass/skip result as before
- [x] **T9** Write the committed VM files from the design: `compose.yaml` (exactly `app` and `caddy`, `mem_limit`/`memswap_limit` 2g, `json-file` logging 10m×3, no `ports`/`healthcheck` on `app`, `env_file` path from `APP_ENV_FILE`, Caddy on a pinned `caddy:2.11.<patch>` tag taken from Docker Hub's official page, named volumes, only `SITE_DOMAIN` in its environment). `Caddyfile`: `{$SITE_DOMAIN}`, `reverse_proxy app:10000`, `protocols h1 h2`, no `encode` or `trusted_proxies`. `app.env.example`: every R13 key with a comment and a single-quoted placeholder. `compose.env.example`: exactly `SITE_DOMAIN`, `IMAGE_REPO`, `APP_SHA`. Start `test_azure_deploy_repo_acceptance.py` with the AC13 tests: no tracked real env file, no `neon\.tech|gsk_|AIza` in the example, and every value single-quoted — Files: `deploy/compose.yaml`, `deploy/Caddyfile`, `deploy/app.env.example`, `deploy/compose.env.example`, `backend/tests/unit/test_azure_deploy_repo_acceptance.py` — Serves: R9, R10, R11, R12, R13, R29
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_azure_deploy_repo_acceptance.py` → all pass
- [x] **T10** Write the failing input-validation tests first (security-critical). Build the stub harness: a temp `DEPLOY_DIR` with `.env`, `state/` and `APP_ENV_FILE`, plus stub `docker` and `curl` on `PATH` that log `$PWD` and argv to `$STUB_LOG`, with the script run from a different directory. Cases from AC14 and AC17:
  - SHA: `abc`, 39 characters, upper-case hex, `<sha>; rm -rf /`, empty and unset → exit 2 and an empty stub log
  - forbidden keys (`DATABASE_URL`, `TEST_DATABASE_URL`, `TEST_APP_DATABASE_URL`, `SEED_ADMIN_PASSWORD`), each unquoted, single-quoted and double-quoted, plus lower-case `database_url` and `export DATABASE_URL=…` → exit 3, no `pull` or `compose up`
  - missing `TRUSTED_PROXY_COUNT`, `TRUSTED_PROXY_COUNT='2'`, a missing `JWT_SECRET`, `SPIKE_ENABLED='true'` → exit 3
  - an extra key in `.env`, or an `IMAGE_REPO` outside `ghcr.io/<owner>/supportops` → exit 3
  - a valid all-single-quoted file with a `# DATABASE_URL=…` comment line, and `deploy/app.env.example` with placeholders filled, both pass the check
  - a held `deploy.lock/` → exit 7

  — Files: `backend/tests/unit/test_deploy_script.py` — Serves: R14, R17
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_deploy_script.py` → fails, because `deploy/deploy.sh` doesn't exist yet (skips if no bash)
- [x] **T11** Implement the front half of `deploy.sh`: `set -euo pipefail`; `read_sha` (`SSH_ORIGINAL_COMMAND`, else `$1`; full match on `^[0-9a-f]{40}$`; the input is never echoed); `cd "$DEPLOY_DIR"`; a `mkdir` lock with a `trap` that removes it; `check_compose_env`; and `check_secrets_file`, which parses like Compose (trim, skip blank and `#` lines, strip `export `, compare keys upper-cased, unquote, cut ` #` comments on unquoted values, last occurrence wins). Print key names only. Exit codes 2, 3 and 7 as in the design — Files: `deploy/deploy.sh` — Serves: R14, R17
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_deploy_script.py` → all T10 tests pass
- [x] **T12** Write the failing deploy-flow tests from AC18 and AC20:
  - pull fails → exit 4, no `compose up`
  - new SHA unhealthy (`STUB_UNHEALTHY_SHA`) → `compose up` again on the previous SHA, exit 5, state files unchanged
  - `STUB_IMAGE_OVERRIDE` → exit 5
  - healthy → exit 0, `state/current` is the new SHA, `state/previous` the old one
  - every probe is `compose … exec -T app`, and the stub `curl` is never called
  - no previous SHA and unhealthy → exit 6, with no `down` or `rm` in the log
  - redeploying the current SHA keeps `previous`
  - prune removes every tag except current and previous
  - every logged `docker compose` call ran in `DEPLOY_DIR`

  Use `HEALTH_TIMEOUT_SECONDS=2` and `HEALTH_INTERVAL_SECONDS=1` — Files: `backend/tests/unit/test_deploy_script.py` — Serves: R18, R20, R25
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_deploy_script.py` → the new flow tests fail, and the T10 tests still pass
- [x] **T13** Implement the rest of `deploy.sh`: `docker pull` (exit 4 on failure); `prev` from `state/current`; `set_app_sha` (temp file, then `mv`); `compose up -d app`; `wait_healthy` with the in-container `python urllib` probe from the design; `running_image` compared with `$IMAGE_REPO:$sha`; rollback (exit 5 or 6) or first-deploy failure (exit 6, app left in place); state files written through temp files and `mv`; `compose up -d caddy` (exit 8); `prune_images` with `|| true`. Add the usage header with the exit codes — Files: `deploy/deploy.sh` — Serves: R18, R20, R25
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_deploy_script.py` → all pass; `venv/Scripts/python -m pytest -m "not integration"` → all pass
- [x] **T14** Add `scripts/check_compose.sh`: write a temp secrets file with `JWT_SECRET='ab$cd'`, run `docker compose -f deploy/compose.yaml config --format json` with placeholder `IMAGE_REPO`, `APP_SHA=ci`, `SITE_DOMAIN` and `APP_ENV_FILE`, and check the design's `jq` assertions (accepting the byte form of 2 GiB). Then run `compose run --rm --no-deps app printenv JWT_SECRET` and require exactly `ab$cd`. Call it in the `image` job after the build — Files: `scripts/check_compose.sh`, `.github/workflows/ci.yml` — Serves: R9, R12, R13
  - Verify: checked by the CI run in T14b
- [x] **T14b** **(author)** CI run 1 of 2: push the branch and check one CI run. It verifies T7 and T14 together — Files: none — Serves: R1, R2, R9, R12, R13
  - Verify: CI → the `image` job is green, with T7's AC1 step, the existing 2g gating smoke, and T14's compose check logging every assertion as passed. Then tick T7 and T14

## Phase 3: CI deploy job, Render removal, runbook, records and rehearsal (R15, R16, R19, R21-R31)
- [x] **T15** Write the failing repo-acceptance tests for the workflow (AC15, AC16, and the static part of AC21):
  - `deploy` job `needs: [backend, frontend, image]`, the `main`-push condition, `concurrency` with group `deploy-production` and `cancel-in-progress: false`
  - workflow `cancel-in-progress` excludes `refs/heads/main`
  - a settings step that prints `::warning::` and exits 0
  - ssh with `StrictHostKeyChecking=yes` and `UserKnownHostsFile`, without `-v`
  - no `ssh-keyscan` or `StrictHostKeyChecking=no`, no `:latest`, no `render` in `.github/`, and `render.yaml` absent
  - an `always()` step that removes the key file
  - `vars.*`/`secrets.*` used only in `env:`

  — Files: `backend/tests/unit/test_azure_deploy_repo_acceptance.py` — Serves: R15, R16, R19, R21, R22
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_azure_deploy_repo_acceptance.py` → the new tests fail, and the AC13 tests still pass
- [x] **T16** Rewrite the `deploy` job as in the design: the settings check (warning, `ready` output), the SSH files written under `umask 077`, `ssh -T … "$GITHUB_SHA"`, the public `/health` retry (12×5 s, 200 plus `"db":"ok"`), and `always()` cleanup. Set `permissions: contents: read`, with no checkout. Change the workflow concurrency to `cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}`. Remove the Render hook step, `RENDER_DEPLOY_HOOK_URL` and the `:latest` retag. Delete `test_ci_deploy_runs_after_ci_on_main_with_secret_hook`, and change `test_ci_never_prints_secrets` to forbid `echo`/`printf` of `DEPLOY_SSH_KEY` — Files: `.github/workflows/ci.yml`, `backend/tests/unit/test_m0b_repo_acceptance.py` — Serves: R15, R16, R19, R21, R22
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_azure_deploy_repo_acceptance.py backend/tests/unit/test_m0b_repo_acceptance.py` → all pass, except the `render.yaml` absence test and the "no `render` in `.github/`" test, which both pass only after T17 (the workflow comments that name Render are reworded there)
- [x] **T17** Remove Render: delete `render.yaml` and `test_render_yaml.py`; delete `test_render_yaml_*` in the m0b and m1 repo-acceptance files; reword the comments that name Render as the deploy target, and describe 2g as the VM's container limit, not a stand-in — Files: `render.yaml` (deleted), `backend/tests/unit/test_render_yaml.py` (deleted), `backend/tests/unit/test_m0b_repo_acceptance.py`, `backend/tests/unit/test_m1_repo_acceptance.py`, `backend/src/supportops/config.py`, `backend/src/supportops/api/health.py`, `.env.example`, `scripts/smoke_container.sh`, `.github/workflows/ci.yml` (comments) — Serves: R22
  - Verify: `venv/Scripts/python -m pytest -m "not integration"` → all pass, including the `render.yaml` absence and "no `render` in `.github/`" tests left failing at T16 (ADR-0023's T25 tests still skip); `venv/Scripts/python -m ruff check .` → clean
- [x] **T18** Write runbook part 1 (`docs/runbook-azure-vm.md`), following the design's conventions (each block labelled `as azureuser` or `as deploy`; all commands bash):
  - the Azure NSG (22/80/443 only, with a note that Docker bypasses `ufw`), a static IP and the DNS `A` record (set before the first Caddy start)
  - Docker Engine and the Compose plugin from Docker's apt repo, and the `deploy` user (with a note that the `docker` group is root-equivalent)
  - the 2 GB swap file in `/etc/fstab`; `unattended-upgrades` plus the `/var/run/reboot-required` check; password SSH login disabled
  - `/opt/supportops` and `/etc/supportops` (`700`) with `app.env` (`600`, single-quoted) and the project `.env`
  - the `scp` + `sudo install` copy, the "copy by hand when these files change" rule, and the `sha256sum` check
  - the deploy key line (`restrict,command=…`), and pinning the host key into `DEPLOY_KNOWN_HOSTS` checked against `ssh-keygen -lf`
  - the five Actions settings; making the GHCR package public; the R31 rehearsal; "never `down -v`"; restarting Caddy after a new Caddyfile; recovery after SSH drops mid-deploy

  — Files: `docs/runbook-azure-vm.md` — Serves: R12, R13, R16, R17, R23, R31
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_azure_deploy_repo_acceptance.py` → pass (no regressions); the AC29 items (scp command, copy rule, `sha256sum`) are present
- [x] **T19** Write runbook part 2:
  - "Production database setup", moved from the README: the `supportops_app` role; migrate and seed from the laptop with the owner URL entered by `read -rs`; the `"db":"ok"` and sample-orders checks; documents reaching `indexed`
  - the manual rollback command (R25)
  - "Migrations before merge": the `read -rs` step, `alembic -c backend/alembic.ini upgrade head`, the keep-the-old-code-working rule, and the head check
  - the manual check scripts for AC10, AC11 (`curl -sS -o /dev/null -w '%{http_code}\n'` with no `-k`, and the `curl -N` timestamped SSE script) and AC12 (forged `X-Forwarded-For` logins)
  - the R30 measurement procedure (`memory.peak`, `memory.current`, `free -m`, `OOMKilled`, `RestartCount`)

  Point `test_readme_explains_the_production_database` at the runbook section, and add the AC25 tests — Files: `docs/runbook-azure-vm.md`, `backend/tests/unit/test_m1_repo_acceptance.py`, `backend/tests/unit/test_azure_deploy_repo_acceptance.py` — Serves: R24, R25, R26, R30
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_m1_repo_acceptance.py backend/tests/unit/test_azure_deploy_repo_acceptance.py` → all pass
- [x] **T20** Write ADR-0025 (`Supersedes: ADR-0023 (host decision)`):
  - the options and why Oracle ARM was dropped; VM size, region and `amd64`
  - the monthly price from Azure's pricing page (cited). Never invent a price: if the page lists no India South Central price for the VM size, write "estimate $24-37/month, to be replaced by the measured cost" instead. Then the Azure for Students credit, the $40 budget with 50/75/100% alerts, the projected run-out date, and "stop the VM, never pay-as-you-go"
  - Compose + Caddy, the forced-command push deploy, the health-gated rollback, and the SHA state files
  - an empty R30 measurements table with the AC28 columns, marked pending

  Add a status line to ADR-0023 (added lines only), revise ADR-0022's "`arm64` added with an Oracle switch" line, list 0025 in the index, and add the AC26 tests — Files: `docs/adr/0025-azure-vm-host.md`, `docs/adr/0023-deployment-render-oracle.md`, `docs/adr/0022-ci-github-actions.md`, `docs/adr/README.md`, `backend/tests/unit/test_azure_deploy_repo_acceptance.py` — Serves: R27
  - Verify: `venv/Scripts/python -m pytest backend/tests/unit/test_azure_deploy_repo_acceptance.py` → all pass
- [x] **T21** Update the docs and add the AC27 tests:
  - README: the Deploy section describes the VM pipeline; the dev URL becomes `http://localhost:5173/app/`; "Production database setup" becomes a link to the runbook; add a link to "Migrations before merge"
  - roadmap: this feature replaces the Oracle entry, and the `arm64` build dropped out; update M9's deploy task
  - architecture: the host label and the risk row
  - resume map: the "Containerised deploy" row names `deploy/compose.yaml`, `deploy/Caddyfile`, `deploy/deploy.sh` and ADR-0025

  — Files: `README.md`, `docs/02-roadmap.md`, `docs/01-architecture.md`, `docs/04-resume-map.md`, `backend/tests/unit/test_azure_deploy_repo_acceptance.py` — Serves: R28
  - Verify: the local suite (see the top of this file; don't run `scripts/check.sh`) → all pass
- [x] **T21b** **(author)** CI run 2 of 2: push the branch and check one CI run of everything since T14b — Files: none — Serves: R15, R16, R19, R21, R22, R28
  - Verify: CI → every job is green (full backend suite, frontend, `image`), and on this PR the `deploy` job is skipped or ends green with the settings warning
  - Evidence (2026-12-25): CI run 51720060320, green.
- [x] **T22** **(author, VM)** Build the VM with runbook part 1 and run the host checks: AC22 (`swapon --show` survives a reboot, `systemctl is-enabled unattended-upgrades` prints `enabled`, `sshd -T` shows `passwordauthentication no`); AC13 (`stat -c '%a %U'` prints `600 deploy`); AC29 (the `sha256sum` copies match this branch); AC17 (`ssh … 'id'` and `ssh …` with no command both fail) — Files: none (VM only) — Serves: R13, R17, R23
  - Verify: the runbook's check commands → each prints the result the AC names
  - Evidence (2026-12-25): Docker 29.10.2, Compose v5.8.1; the 2 GB swap survives a reboot; `unattended-upgrades` enabled; `passwordauthentication no`; `app.env` is `600 deploy`. AC29: the `sha256sum` of `compose.yaml`, `Caddyfile` and `deploy.sh` on the VM matches this branch. AC17: `ssh` with the CI key and no command is refused with exit 2 (PTY denied); `'id'` also exits 2. The pinned host key's fingerprint matches the VM's own.
- [x] **T23** **(author, VM)** Run the R31 rehearsal: set up the `prod` database (runbook part 2, API checks only), then `sudo -u deploy bash /opt/supportops/deploy.sh 12acc36e7fbd5b4cba91d98cc074ff46927b2f00`. Check AC30 (image SHA, `state/current`, public `/health` 200 with `"db":"ok"` and no `-k`), AC23 before merge (the `sudo grep -o '^[A-Z_]*DATABASE_URL='` check, which prints key names only), AC10 (`2147483648 2147483648`, and `ss -tlnp` shows only 22/80/443), AC11 (health and SSE timing), and AC22's after-reboot public `/health`. After 10+ minutes idle, one demo login through the public domain must not return 500; if it does, save the traceback from `docker compose logs app` (run this before AC12, which uses up the demo logins). Run AC12 (the last forged login gets 429) **last**: it uses up the author's IP's demo logins for an hour — Files: none (VM only) — Serves: R9, R10, R11, R12, R24, R31
  - Verify: the runbook's AC10, AC11, AC30 and then AC12 commands → each prints the expected result; the idle demo login is not a 500 (or its traceback is saved); `/app/*` returns 404 (that image has no SPA, as the spec expects)
  - Evidence (2026-12-25):
    - Rehearsal: deployed `12acc36`, exit 0; public `/health` 200 with `"db":"ok"`, also after a VM reboot; only 22/80/443 public; memory `2147483648 2147483648`; `app.env` holds only `APP_DATABASE_URL`.
    - SSE: 10 chunks, the first token 0.74 s before the last. Idle login on the VM after 14 min: 201 in 2.1 s. One earlier laptop login hung: the request reached the app (demo user created_at 06:36:20 UTC) but no response was logged minutes later; likely a dead pooled connection; repeat the idle test after the merge.
    - AC12: 429 once the 5 logins/hour were used, despite forged `X-Forwarded-For`.
- [x] **T23b** **(author, laptop)** Test the forced command before the merge. Set the five GitHub Actions settings from R16: secrets `DEPLOY_SSH_KEY`, `DEPLOY_KNOWN_HOSTS`, `DEPLOY_HOST`; variables `DEPLOY_USER`, `PUBLIC_BASE_URL`. Then, from the laptop, run the deploy the way CI does (runbook, Part 1, step 12), with the CI deploy key and the pinned host key: `ssh -T -i <ci key> -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$HOME/.ssh/known_hosts.supportops" <deploy user>@<host> 12acc36e7fbd5b4cba91d98cc074ff46927b2f00; echo "exit=$?"` — Files: none — Serves: R16, R17, R18
  - Verify: the command prints `exit=0`, and `state/current` on the VM holds `12acc36e7fbd5b4cba91d98cc074ff46927b2f00`
  - Evidence (2026-12-25): forced-command deploy with the pinned host key, exit 0; `'id'` refused with exit 2; the five Actions settings saved; `state/current` holds `12acc36e7fbd5b4cba91d98cc074ff46927b2f00`.

## Phase 4: finish
- [ ] **T24** Run `/validate 05-azure-vm-deploy` → every before-merge acceptance criterion has evidence; after-merge criteria (AC19-AC21, AC23 after-merge part, AC24, AC28) are reported as pending
- [ ] **T25** Run `/test-feature 05-azure-vm-deploy` → all acceptance tests pass
- [ ] **T26** Run `/code-review-feature 05-azure-vm-deploy` → verdict is not CHANGES REQUESTED. If review fixes change anything in `deploy/`, copy the files to the VM again (the runbook's `scp` + `sudo install` step) and repeat the `sha256sum` check against this branch
- [ ] **T27** Run `/learn` (learning kit) → note written

After merge (not part of `/build`, done by the author with the runbook): check AC19 and AC21 in the first `main` deploy log; check AC23's SPA part (sample orders, documents `indexed`); check AC20 after a second deploy; run the AC24 rollback and roll forward; run the R30 measurements and fill ADR-0025's table (AC28) in a follow-up commit.
