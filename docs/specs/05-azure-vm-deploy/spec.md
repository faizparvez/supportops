# Spec 05: Azure VM deploy

- **Status:** Approved
- **Branch:** feat/05-azure-vm-deploy
- **Roadmap milestone:** Oracle migration (after M2), replaced by this feature: the host is now an Azure `linux/amd64` VM, not the Oracle ARM VM
- **Date:** 2026-12-24

## Overview

Right now nothing is hosted. No Render service was ever created, and the roadmap's "Oracle migration" was never built. This feature puts the API, the in-process ingestion worker and the React SPA on one Azure VM that the author already owns, served at the author's own domain over HTTPS. Visitors and interviewers get a live demo, and later milestones get a deploy pipeline that already works.

The VM:

- region India South Central
- Ubuntu 24.04, `amd64`
- 2 vCPU, 3.8 GB RAM, no swap
- 27 GB free disk
- SSH already works

The feature has five parts:

1. The Docker image also builds the SPA, and FastAPI serves it from the same origin (ADR-0024).
2. Docker Compose on the VM runs two containers: the app and Caddy, which handles automatic HTTPS.
3. The CI `deploy` job replaces the Render hook. It deploys the exact SHA image over SSH, checks `/health`, and rolls back on failure.
4. A runbook covers the VM, the production database, rollback and migrations.
5. A new ADR supersedes ADR-0023's host decision.

It is needed now because M3 made the product demoable, and the M0b measurements showed the real dependency set doesn't fit Render free (ADR-0023, "Measurements (M0b)").

**How this differs from the roadmap entry.** The roadmap planned the Oracle Always Free ARM VM. That plan included a `linux/arm64` image build in CI and setting the CI memory gate "from the 2g stand-in to the VM's real memory limit". On an `amd64` host, the arm64 build task drops out: the existing `linux/amd64` image is the one deployed. The 2g gate now *is* the real container limit (R8), so only its wording changes. The roadmap's acceptance check "the spike runs there with the reranker on" becomes "record app memory on the VM after real chats" (R30), and the spike stays off in production.

## Depends on

- **M0b (done):** the `linux/amd64` Dockerfile with baked-in models, built only in CI. It runs as non-root UID 10001, listens on `PORT=10000` and starts uvicorn with `--no-proxy-headers`. M0b also built the CI `image` job (2g no-swap gating smoke, GHCR push of `:<sha>` on `main`), the `deploy` job (`:latest` retag plus the Render hook), `render.yaml`, and the `/health` contract: always 200, with a `db` field, a 3 s connect bound and a 4 s overall bound (ADR-0023).
- **M1 (done):** the same-origin cookie and CSRF design (ADR-0024). SPA pages live under `/app/*` (`frontend/src/App.tsx`). `client_ip()` reads `X-Forwarded-For` using `TRUSTED_PROXY_COUNT` (`backend/src/supportops/demo/client_ip.py`). `APP_ENV=production` refuses short `JWT_SECRET` and `IP_HASH_SECRET` values (`config.py`, `require_secrets`). The README section "Production database setup" (Neon `prod` branch, `supportops_app` role, migrating and seeding from the laptop).
- **M2 (done):** `WORKER_IN_PROCESS` and `WORKER_POLL_SECONDS` both default from `APP_ENV`. Outside development the worker runs inside the API and polls every 600 s (`resolve_worker_defaults`). In-process, the worker and the chat share one bge-small embedder through `ModelCache`. `python -m supportops.jobs` also exists as a separate process.
- **M3 (done):** SSE chat via `sse-starlette`, with `X-Accel-Buffering: no`, `Cache-Control: no-store` and a 15 s ping (`api/chat.py`); the per-IP chat and login limits.
- **External, owned by the author before building:**
  - the VM
  - a domain whose DNS the author controls
  - the Neon `prod` branch (empty today)
  - a GitHub repository where Actions secrets and variables can be set
- **Docs this feature writes to:**
  - a new ADR-0025, plus the index in `docs/adr/README.md`
  - a status line on ADR-0023
  - ADR-0022's `arm64` line
  - `docs/02-roadmap.md` (the Oracle section and M9's deploy task)
  - `docs/01-architecture.md` (the host label in the component diagram)
  - `README.md` (Deploy, Production database setup, the dev URL)
  - `.env.example`
  - `docs/04-resume-map.md` ("Containerised deploy" row)
  - the new runbook

  `CLAUDE.md`'s "Deploy" summary line is the author's to update.

## User stories

- As a visitor, I want to open the demo at a real HTTPS domain and use the login, orders and chat pages, so that I can try SupportOps without installing anything.
- As a visitor, I want chat answers to stream token by token through the proxy, so that the demo feels as responsive as it does locally.
- As the author, I want every green `main` commit deployed automatically as the exact image CI tested, and rolled back if it isn't healthy, so that a bad merge never leaves the demo down.
- As the author, I want one runbook for building the VM, setting up the production database, rolling back and running migrations, so that I can rebuild or repair the host from the docs alone.
- As an interviewer reading the repo, I want the host decision recorded as an ADR with measured memory from real traffic, so that I can see why this host was chosen and that it fits.

## Requirements

**SPA in the image (ADR-0024)**

- **R1** The Dockerfile shall build the SPA in a separate Node stage:
  - Node 22, the version the CI `frontend` job uses
  - `npm ci` from `frontend/package-lock.json`, then `npm run build`
  - only the build output is copied into the runtime stage

  The runtime image shall contain no `node_modules`, no frontend sources and no Node runtime. The built files shall sit at a fixed path outside `/app/frontend`, so the existing CI check "no `frontend/` in `/app`" stays valid.
- **R2** `.dockerignore` shall let in only the frontend files the build needs: sources, `package.json`, `package-lock.json`, configs and `index.html`. It shall still keep out `node_modules/`, `dist/`, every `.env*` file, `venv/`, `.models/` and `docs/`.
- **R3** The SPA's built asset URLs shall be under `/app/`, using Vite's `base`. Every file the SPA needs is then served under `/app`, and no SPA file can collide with an API path. The Vite dev proxy and the relative API URLs keep working in development.
- **R4** When the built SPA directory is configured and exists, FastAPI shall serve it. Every `GET` (and `HEAD`) under `/app`:
  - returns the matching file when it names a built file
  - returns `index.html` (200, `text/html`) for any other path, so deep links such as `/app/chat` and `/app/orders` load the SPA on refresh
  - is the exception: a path under the built assets directory that names no file returns 404, never `index.html`

  So a browser never gets HTML for a missing script.
- **R5** API paths shall never return the SPA:
  - any path outside `/app` that matches no route returns FastAPI's JSON 404
  - every existing API route answers exactly as before
- **R6** `GET /` shall redirect to `/app/`, where the SPA's catch-all route takes the visitor to `/app/login`.
- **R7** `index.html` shall be served with `Cache-Control: no-cache`, so a new deploy is picked up on the next load. Content-hashed assets shall be served with a long-lived immutable cache header.
- **R8** When the SPA directory is not configured, or doesn't exist (development, unit tests), the app shall start normally, and paths under `/app` shall return 404. Development keeps using the Vite dev server. The new setting shall be a typed `Settings` field documented in `.env.example`. The image shall set it to the built path.

**Compose and Caddy on the VM**

- **R9** A committed Compose file shall define exactly two services:
  - **`app`:**
    - the image `ghcr.io/<owner>/supportops:<sha>`, with the SHA taken from a variable, never `:latest`
    - `mem_limit: 2g` and `memswap_limit: 2g`, so the container gets no swap. This matches the CI gating smoke (`--memory 2g --memory-swap 2g`), and without `memswap_limit` the container could swap as much again as its limit ([Compose container spec: `mem_limit`, `memswap_limit`](https://docs.docker.com/reference/compose-file/container-spec/)).
    - `restart: unless-stopped`
    - `env_file:` the VM secrets file (R13). `app` is the only service that gets it.
    - **no published ports**
    - **no `healthcheck:`** (and the image defines no `HEALTHCHECK`). `/health` pings the database, so a periodic check would keep Neon's `prod` branch awake around the clock. Health is checked only during a deploy (R18) and by hand.
    - log rotation: the `json-file` driver with `max-size: 10m` and `max-file: 3`
  - **`caddy`:**
    - a pinned Caddy image version
    - publishes 80 and 443
    - its data and config directories on named volumes, so certificates survive restarts and redeploys. Caddy's data directory must be "writeable and persistent" ([Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)).
    - `restart: unless-stopped`
    - `environment:` the site domain only. No `env_file`, so Caddy never sees a secret.
    - log rotation: the `json-file` driver with `max-size: 10m` and `max-file: 3`
- **R10** A committed Caddyfile shall serve the site at a domain read from an environment variable, never written in the repo. It reverse-proxies every path to `app:10000` on the Compose network, with automatic HTTPS. It shall not add response buffering or compression to `text/event-stream` responses. Caddy flushes `text/event-stream` responses immediately and ignores `flush_interval` for them ([Caddy `reverse_proxy`](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)).
- **R11** When a client sends a forged `X-Forwarded-For`, the IP the API counts shall still be the client's real address. Caddy ignores incoming `X-Forwarded-*` values unless the sender is a configured trusted proxy, and sets the header from the connection ([Caddy `reverse_proxy`](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)). No `trusted_proxies` shall be configured. With `TRUSTED_PROXY_COUNT=1`, `client_ip()` then takes the entry Caddy wrote.
- **R12** Only Caddy shall publish ports. The `app` container is reachable only on the Compose network. Docker-published ports bypass `ufw` ([Docker packet filtering and firewalls](https://docs.docker.com/engine/network/packet-filtering-firewalls/)). The VM's exposure is therefore set by what Compose publishes and by the Azure network security group, which allows inbound 22, 80 and 443 only.

**Production environment (VM only)**

- **R13** The production secrets shall live only in one secrets env file on the VM:
  - outside any git checkout
  - owned by the deploy user
  - mode `600`
  - read only by the `app` service through `env_file:` (R9). It is never passed to Compose as `--env-file` and never named `.env` in the Compose project directory, so Compose never uses it for interpolation and Caddy never receives it.

  Every value in it shall be **single-quoted** (`KEY='value'`). Compose interpolates `$` in unquoted and double-quoted `env_file` values, so a secret containing `$` would be silently changed; single-quoted values are taken literally ([Compose `env_file` format](https://docs.docker.com/reference/compose-file/services/#env_file-format)).

  It is never committed, and never copied to CI or the image. It shall set:

  | Key | Value |
  |---|---|
  | `APP_ENV` | `production` |
  | `APP_DATABASE_URL` | the `supportops_app` role on the Neon `prod` branch |
  | `JWT_SECRET`, `IP_HASH_SECRET` | new values used nowhere else, at least 32 bytes |
  | `GROQ_API_KEY`, `GOOGLE_API_KEY` | the chat keys |
  | `TRUSTED_PROXY_COUNT` | `1` |
  | `WORKER_POLL_SECONDS` | `600` |
  | `SPIKE_ENABLED` | `false` |
  | `CORS_ORIGINS` | `[]` |
  | `ONNX_THREADS` | `2` (the VM's vCPU count; ADR-0009 caps threads) |

  The two non-secret values Compose needs, the **site domain** (for Caddy) and the **image SHA** (for `app`), are kept apart from the secrets: in a separate non-secret file in the deploy directory, or passed by the deploy script (the design decides). Caddy receives only the site domain.

  The repo holds only committed examples with placeholders, with every secret placeholder single-quoted.
- **R14** The secrets file shall never contain `DATABASE_URL` (the owner role), any `TEST_*_DATABASE_URL`, or `SEED_ADMIN_PASSWORD`. The deploy script (R17) shall enforce this in code. It exits non-zero before pulling or restarting anything when the env file:
  - defines any of those keys, or
  - lacks `APP_DATABASE_URL`, `JWT_SECRET`, `IP_HASH_SECRET`, `TRUSTED_PROXY_COUNT=1` or `SPIKE_ENABLED=false`

  The check shall parse each line the way Compose does for keys and quoting: a value may be unquoted, single-quoted or double-quoted (`TRUSTED_PROXY_COUNT='1'` counts as `1`, `DATABASE_URL='postgres://…'` is still refused), and comment and blank lines are ignored (a commented-out `# DATABASE_URL=…` is not a violation).

**CI deploy job (replaces the Render hook)**

- **R15** On a push to `main`, after `backend`, `frontend` and `image` have all passed, the `deploy` job shall deploy the image tagged with that commit's SHA. It shall not belong to the workflow-wide `cancel-in-progress` group. It shall use its own concurrency group with `cancel-in-progress: false`, so a newer push queues behind a running deploy instead of killing it mid-way.
- **R16** The job shall read these settings:

  | Name | Kind | Holds |
  |---|---|---|
  | `DEPLOY_SSH_KEY` | secret | the dedicated private key, used for nothing else |
  | `DEPLOY_KNOWN_HOSTS` | secret | the VM's pinned host-key line |
  | `DEPLOY_HOST` | secret | the VM address (a secret, not a variable, so Actions masks it everywhere, AC21) |
  | `DEPLOY_USER` | variable | the deploy user |
  | `PUBLIC_BASE_URL` | variable | `https://<domain>` |

  When any of these is unset, the job shall print a `::warning::` naming the missing ones (names only) and exit 0 without contacting the VM. SSH shall run with strict host-key checking against `DEPLOY_KNOWN_HOSTS` only, with no `ssh-keyscan` at deploy time and no `StrictHostKeyChecking=no`.
- **R17** The key shall be limited on the VM to one action. It is restricted in `authorized_keys` (`restrict` plus a forced `command=`; [sshd(8) AUTHORIZED_KEYS FILE FORMAT](https://man.openbsd.org/sshd#AUTHORIZED_KEYS_FILE_FORMAT)) to running a committed deploy script, so it can't open a shell or forward ports. The script shall accept only a 40-character lowercase hex SHA, read from `SSH_ORIGINAL_COMMAND`, and reject anything else with a non-zero exit.
- **R18** For a valid SHA, the deploy script shall:
  1. Validate the secrets file (R14).
  2. Pull `ghcr.io/<owner>/supportops:<sha>`. If the pull fails, it exits non-zero with the running stack untouched.
  3. Record the currently running SHA as "previous".
  4. Start `app` on the new SHA.
  5. Wait, up to a bounded timeout set in the design, until `/health` returns 200 with `"status":"ok"` and `"db":"ok"`, requested **inside the `app` container** (`docker compose exec`, with a tool the image already contains), not through Caddy. A certificate, DNS or Caddy problem therefore can never roll back a good image.
  6. Confirm the running `app` container's image is the requested SHA tag.
  7. Record the new SHA as "current".

  When step 5 or 6 fails and a previous SHA exists, it shall start `app` on the previous SHA, wait for it to become healthy, print which SHA is now running, and exit non-zero. The CI job then fails.

  When step 5 or 6 fails and there is **no** previous SHA (the first deploy), it shall exit non-zero and leave the failed `app` container in place (no `down`, no `rm`), so `docker compose logs app` still shows why it failed.
- **R19** After the script succeeds, the CI job shall request `${PUBLIC_BASE_URL}/health` from the runner and require 200 with `"db":"ok"`. This proves DNS and TLS from outside the VM. It is the only check that goes through Caddy. A failure here fails the job but does not roll back, because the image already proved healthy inside the VM (R18 step 5).
- **R20** After a successful deploy, the script shall remove local `supportops` images other than the current and previous SHAs, so the 27 GB disk doesn't fill up.
- **R21** No secret shall reach the logs:
  - the private key is written to a file with mode `600` on the runner and deleted at job end
  - SSH runs without `-v`
  - the job prints only the SHA, step names, HTTP codes and the health JSON
- **R22** Render shall be removed:
  - `render.yaml` is deleted
  - the Render hook step and `RENDER_DEPLOY_HOOK_URL` are removed from the workflow
  - the `:latest` retag is removed, because no host reads `:latest` any more
  - comments and docs that name Render as the deploy target are updated

  The 2g gating smoke stays unchanged. Its comments and the README describe 2g as the VM's container limit, not a stand-in.

**Runbook**

- **R23** A runbook in `docs/` shall cover building the VM from a fresh Ubuntu 24.04 image. Every command shall be bash:
  - one deploy directory on the VM holding the Compose file, the Caddyfile and the deploy script. They are **copied by hand** from a checkout of the repo (`scp`), never by CI: the deploy job sends only a SHA (R17). The runbook gives the copy command and says that when a change to any of these files is merged, the author copies the new versions to the VM by hand, before the merge when the change must be live for the new image to work. It also gives the check that the VM's copies match the repo (`sha256sum` on both sides).
  - Docker Engine and the Compose plugin from Docker's apt repository
  - a non-root deploy user, and the fact that the `docker` group is root-equivalent
  - a 2 GB swap file made persistent in `/etc/fstab`, for the host only (the app container has none, R9)
  - automatic security updates through `unattended-upgrades`. It is installed by default on Ubuntu Server, and `Automatic-Reboot` defaults to `false` ([Ubuntu: automatic updates](https://ubuntu.com/server/docs/how-to/software/automatic-updates/)). The runbook says how to check `/var/run/reboot-required` and reboot by hand.
  - password SSH login disabled
  - the Azure network security group (inbound 22, 80, 443 only)
  - a static public IP and the DNS `A` record
  - the secrets env file (R13) and the separate non-secret Compose values
  - installing the deploy key with its forced command (R17)
  - pinning the host key into `DEPLOY_KNOWN_HOSTS`
  - making the GHCR package **public** once, after the first push, so the VM pulls with no credential (no registry token on the VM)
  - the first deploy
- **R24** The runbook shall contain the production database setup (moved from the README's "Production database setup", which then links to it):
  1. the `supportops_app` role
  2. migrating and seeding from the laptop with the owner URL entered by `read -rs`, never stored on the VM
  3. the check that `/health` reports `"db":"ok"` and that "Try as customer" shows the sample orders
  4. the seeded documents reaching `indexed` through the in-process worker
- **R25** The runbook shall give a manual rollback: one command run on the VM with a chosen earlier SHA, which goes through the same validation and health check as R18.
- **R31** Pre-merge rehearsal. Before this branch merges, the author shall prove the host end to end with an image that already exists:
  1. set up the VM with the runbook (R23) and the `prod` database (R24, API checks only)
  2. copy this branch's Compose file, Caddyfile and deploy script to the VM (R23)
  3. deploy `main`'s existing image `12acc36e7fbd5b4cba91d98cc074ff46927b2f00` (M3) by hand through the deploy script

  This proves Docker, the memory limit, Caddy, HTTPS, the forced-command key and Neon before CI ever deploys. That image has no SPA, so `/app/*` returns 404 in the rehearsal and the SPA checks wait for the first post-merge deploy. The first CI deploy then has a previous SHA to roll back to.
- **R26** The runbook shall state that migrations run against `prod` **before** a feature that needs them is merged. The image deployed at that moment is still the old one, so a migration must keep the running code working (add first, remove in a later feature). The runbook gives the procedure: the owner URL entered by `read -rs`, then `alembic upgrade head`, run from the laptop on the feature branch (no migrations in the image, nothing on the VM or in CI). It also gives the check that `prod` is at the expected head before merging.

**Records and docs**

- **R27** A new ADR-0025 shall record the host decision and supersede ADR-0023's host decision. It covers:
  - the options and the reasons, including why Oracle ARM is no longer the plan
  - VM size, region and architecture
  - cost and how it is paid: Azure for Students credit, guarded by the existing $40 monthly Azure budget with alerts at 50/75/100%. Pay-as-you-go is never used; when the credit runs out the VM is stopped and the decision revisited
  - the deploy pipeline and the rollback rule
  - the measurements from R30

  ADR-0023 shall gain a status line pointing to ADR-0025, with its earlier text left unchanged (`docs/adr/README.md`). The index shall list ADR-0025. ADR-0022's "`arm64` added with an Oracle switch" shall be revised to match.
- **R28** `docs/02-roadmap.md` shall record that this feature replaces the Oracle migration entry (an `amd64` Azure VM, no `arm64` build) and update M9's "production deploy on Render (or Oracle…)" task. The README "Deploy" section shall describe the VM pipeline and the dev URL change from R3, if any. `docs/01-architecture.md`'s host label and the resume-map row shall point at the new files.
- **R29** `.env.example` shall document the new SPA directory setting (R8). The committed VM env example (R13) shall list every production key with a comment and a placeholder.
- **R30** After the first successful deploy, the author shall:
  1. run at least 10 real chat turns through the public domain with the reranker on, including at least one cited answer and one abstention
  2. let the seeded documents index through the in-process worker
  3. record in ADR-0025 the `app` container's peak memory (cgroup v2 `memory.peak`, read inside the container), its current memory, the host's `free -m` (swap used included), the `OOMKilled` flag and the restart count

  The spike is not turned on for this (R13).

## Acceptance criteria

Each criterion is tagged **[before merge]** (checked on this branch: CI, tests, docs, or the VM rehearsal in R31) or **[after merge]** (needs the first CI deploy of this branch's image from `main`). `/validate` reports [after merge] criteria as **pending**, not failed, until that deploy has run. AC23 is split: its API part is before merge, its SPA part after.

- [ ] **AC1** [before merge] (R1) In CI, the image job's checks pass, extended so that `docker run --rm <image> sh -c 'test ! -d /app/frontend && ! command -v node && test -z "$(find / -name node_modules -type d 2>/dev/null)"'` exits 0, and the built `index.html` exists at the configured SPA path.
- [ ] **AC2** [before merge] (R2) `.dockerignore` re-excludes `frontend/node_modules` and `frontend/dist`. In CI, a build-context listing (or the image check above) shows no `node_modules`, `.env` or `dist` copied from the host.
- [ ] **AC3** [before merge] (R3) `cd frontend && npm run build` produces an `index.html` whose `<script>` and `<link>` URLs all start with `/app/`. This is checked by a grep in CI or by a Vitest test.
- [ ] **AC4** [before merge] (R4) Pytest against `create_app()` with a temporary SPA directory checks:
  - `GET /app/chat`, `GET /app/orders` and `GET /app/anything/deep` each return 200 `text/html` with the `index.html` body
  - `GET /app/assets/<real file>` returns that file
  - `GET /app/assets/missing.js` returns 404 and no HTML
- [ ] **AC5** [before merge] (R5) In the same test, `GET /nope`, `GET /orders/does-not-exist-route/x` and `POST /app/chat` do not return the `index.html` body: the first two return a JSON 404. A parametrised test over `app.routes` shows every API route outside `/app` still resolves to its own handler.
- [ ] **AC6** [before merge] (R6) Pytest: `GET /` returns a redirect whose `Location` is `/app/`.
- [ ] **AC7** [before merge] (R7) Pytest: `index.html` responses carry `Cache-Control: no-cache`, and a hashed asset carries a header containing `immutable`.
- [ ] **AC8** [before merge] (R8) Pytest: with the setting unset, and with it pointing at a missing directory, `create_app()` starts, `GET /health` returns 200 and `GET /app/chat` returns 404. `grep` finds the setting in `.env.example`.
- [ ] **AC9** [before merge] (R9, R12) `docker compose -f <compose file> config` succeeds in CI, with placeholder values. Its output shows the following:
  - `app` has `mem_limit` and `memswap_limit` both equal to 2 GiB, `restart: unless-stopped`, no `ports`, and an image reference ending in the SHA variable, not `latest`
  - `caddy` publishes only 80 and 443 and has named volumes for its data and config
  - `app` has an `env_file` and no `healthcheck`; `caddy` has no `env_file`, and its `environment` holds only the site domain
  - both services use the `json-file` log driver with `max-size: 10m` and `max-file: 3`
  - with a placeholder secrets file containing `JWT_SECRET='ab$cd'`, the rendered `app` environment shows `ab$cd` unchanged
- [ ] **AC10** [before merge] (R9, R12) On the VM, `docker inspect -f '{{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' <app container>` prints `2147483648 2147483648`. `sudo ss -tlnp` shows listeners on public interfaces only for 22 (sshd) and 80/443 (docker-proxy for Caddy).
- [ ] **AC11** [before merge] (R10) From the laptop, `curl -sS -o /dev/null -w '%{http_code}\n' https://<domain>/health` prints `200` with no `-k`, so the certificate is valid. (Not `curl -I`: that sends `HEAD`, and `/health` is `GET`-only, so it returns 405.) A `curl -N` chat script prints each SSE event with a timestamp: for a cited answer, the first `token` event arrives at least 0.5 s before `done`, and every event arrives as its own line group.
- [ ] **AC12** [before merge] (R11) From the laptop, `DEMO_CUSTOMERS_PER_HOUR + 1` one-click demo logins to `https://<domain>/demo/...` within an hour, each with a different forged `X-Forwarded-For` value, end with the last one returning 429. All of them were counted as one IP.
- [ ] **AC13** [before merge] (R13) `git ls-files` shows no real env file. The committed VM env example contains only placeholders: `grep -E 'neon\.tech|gsk_|AIza'` on it finds nothing. On the VM, `stat -c '%a %U' <env file>` prints `600 <deploy user>`.
- [ ] **AC14** [before merge] (R14) A bash test runs in CI with stub `docker` and `curl` commands on `PATH`. For an env file containing `DATABASE_URL=...`, or `TEST_DATABASE_URL=...`, or `SEED_ADMIN_PASSWORD=...`, or missing `TRUSTED_PROXY_COUNT=1`, the deploy script exits non-zero and the stub `docker` was never called with `pull` or `compose up`. The same cases written single-quoted and double-quoted (`DATABASE_URL='postgres://x'`, `DATABASE_URL="postgres://x"`) are also refused. A valid file whose values are all single-quoted (`TRUSTED_PROXY_COUNT='1'`, `SPIKE_ENABLED='false'`) and which contains a commented-out `# DATABASE_URL=...` line passes the check.
- [ ] **AC15** [before merge] (R15, R22) `ci.yml` contains a `deploy` job with `needs: [backend, frontend, image]`, the `main`-push condition, and a concurrency group with `cancel-in-progress: false`. `grep -ri 'render' .github/ render.yaml` finds nothing: the file is gone and no Render step remains. No `:latest` tag is created.
- [ ] **AC16** [before merge] (R16) On a PR from this branch, and on any run with the deploy settings unset, the deploy job is skipped or ends green with a warning that names the missing settings. The job's `ssh` invocation uses `StrictHostKeyChecking=yes` and a `UserKnownHostsFile` written from `DEPLOY_KNOWN_HOSTS`. `grep -n 'ssh-keyscan\|StrictHostKeyChecking=no' .github/workflows/ci.yml` finds nothing.
- [ ] **AC17** [before merge] (R17) On the VM, `ssh -i <deploy key> <user>@<host> 'id'` and `ssh -i <deploy key> <user>@<host>` with no command both exit non-zero without running a shell, and the stack is unchanged. The bash test from AC14 shows that `deploy.sh` rejects `abc`, a 39-character string, upper-case hex and `<sha>; rm -rf /`.
- [ ] **AC18** [before merge] (R18) Bash tests with stubs check:
  - a failed pull exits non-zero and never calls `compose up`
  - a health check that never reaches `"db":"ok"` makes the script start `app` on the previous SHA and exit non-zero
  - a running image that differs from the requested SHA also rolls back
  - a healthy deploy records the new SHA and exits 0
  - the health wait goes into the `app` container (the stub `docker` sees a `compose exec` into `app`), never the public URL
  - a failed health check with no previous SHA exits non-zero and never calls `compose down` or `rm` on `app`
- [ ] **AC19** [after merge] (R18, R19) After this branch merges, the `main` run's deploy job is green. Its log shows the SHA, the health JSON from the VM and `https://<domain>/health` returning 200 with `"db":"ok"`. On the VM, `docker inspect -f '{{.Config.Image}}' <app container>` ends with that commit's SHA.
- [ ] **AC20** [after merge] (R20) After two successful deploys, `docker image ls ghcr.io/*/supportops` on the VM lists exactly the current and previous SHAs.
- [ ] **AC21** [after merge] (R21) Searching the deploy job's log for the start of the private key (`BEGIN OPENSSH`), the host address and the secrets file's values finds nothing. The workflow deletes the key file in an `always()` step.
- [ ] **AC22** [before merge] (R23) Following the runbook on the VM, these checks pass:
  - `swapon --show` lists a 2G file, and it survives a `sudo reboot`
  - `systemctl is-enabled unattended-upgrades` prints `enabled`
  - `sshd -T | grep -i passwordauthentication` prints `no`
  - after a reboot, `curl https://<domain>/health` returns 200 with no manual step
- [ ] **AC23** (R24)
  - [before merge] After the runbook's database steps and the R31 rehearsal, `https://<domain>/health` reports `"db":"ok"`, and `sudo grep -o '^[A-Z_]*DATABASE_URL=' <VM secrets file>` prints only `APP_DATABASE_URL=` (key names only, so the check never prints the password).
  - [after merge] "Try as customer" shows the sample orders, and the admin document list shows every seeded document as `indexed`.
- [ ] **AC24** [after merge] (R25) Running the runbook's rollback command with the previous SHA leaves `app` on that SHA, healthy through `https://<domain>/health`. Rolling forward again with the current SHA also succeeds.
- [ ] **AC29** [before merge] (R23) The runbook gives the `scp` command for the Compose file, Caddyfile and deploy script, the "copy by hand when they change" rule, and the `sha256sum` comparison. On the VM, that comparison shows the copies match this branch.
- [ ] **AC30** [before merge] (R31) On the VM, after the rehearsal, `docker inspect -f '{{.Config.Image}}' <app container>` ends with `12acc36e7fbd5b4cba91d98cc074ff46927b2f00`, `https://<domain>/health` returns 200 with `"db":"ok"` and a valid certificate, and the deploy script has recorded that SHA as current.
- [ ] **AC25** [before merge] (R26) The runbook has a "Migrations before merge" section that contains the `alembic ... upgrade head` command, the `read -rs` owner-URL step, the "keep the old code working" rule and the head check. The README links to it.
- [ ] **AC26** [before merge] (R27) `docs/adr/0025-*.md` exists with "Supersedes: ADR-0023 (host decision)". ADR-0023 has a status line naming ADR-0025, and its earlier body text is unchanged (`git diff` shows only added lines there). `docs/adr/README.md` lists 0025. ADR-0022 no longer says "`arm64` added with an Oracle switch".
- [ ] **AC27** [before merge] (R28, R29) `grep -n 'Render' README.md docs/02-roadmap.md` shows Render only in historical or revised notes, not as the deploy target. The roadmap entry states that this feature replaced the Oracle migration and that the `arm64` build dropped out. `docs/04-resume-map.md`'s deploy row names the Compose file, Caddyfile, deploy script and ADR-0025, not `render.yaml`.
- [ ] **AC28** [after merge] (R30) ADR-0025 has a measurements table from the VM with these columns:
  - date and SHA
  - number of chat turns, reranker on
  - `memory.peak` and `memory.current` (MiB)
  - % of 2 GiB
  - host `free -m` used and swap used
  - `OOMKilled=false`
  - `RestartCount=0`

  The peak is below 2 GiB.

## Security, privacy and isolation

- **Who may deploy.** Only the CI `deploy` job on a `main` push, after every job is green, and the author by hand on the VM. The deploy key can run only the deploy script with a validated SHA (R17). It can't open a shell, forward ports or pass arbitrary arguments. A leaked key can at worst redeploy an image that already exists in the registry.
- **Host identity.** The runner trusts only the pinned host key (R16). A first-connection prompt or `ssh-keyscan` at deploy time would let a spoofed host receive the deploy.
- **Secrets stay on the VM.** The database URL, signing keys and LLM keys live only in the secrets env file (`600`, R13). CI holds only the deploy key and the known-hosts line. The image holds no `.env`, which the existing CI check verifies. Logs print no secrets (R21).
- **Least-privilege database.** The running API uses only `APP_DATABASE_URL` (`supportops_app`, `NOBYPASSRLS`), so RLS applies to every query. The owner URL never reaches the VM, and the deploy script refuses an env file that contains it (R14). Migrations use the owner URL from the laptop, entered by `read -rs` (R24, R26). Tenant isolation is unchanged: no query, policy or guard changes in this feature.
- **Rate limits depend on the real client IP.** With Caddy as the only proxy and no `trusted_proxies`, a forged `X-Forwarded-For` can't choose the counted IP (R11, AC12). If a CDN or a second proxy is ever added, `TRUSTED_PROXY_COUNT` must change with it, or limits break (one shared IP) or become spoofable.
- **Network exposure.** Only 80 and 443 (Caddy) and 22 (sshd, key-only) are reachable. The `app` container publishes nothing (R12). Docker bypasses `ufw`, so exposure is controlled by Compose and the Azure network security group, not by `ufw` alone. GitHub-hosted runners have no fixed IP, so port 22 stays open to the internet and relies on key-only authentication.
- **Same-origin cookie.** The SPA and API share the HTTPS origin, so the `SameSite=Lax; Secure; HttpOnly` cookie and the CSRF token work unchanged (ADR-0024). `CORS_ORIGINS=[]`.
- **SPA fallback can't mask the API.** API paths outside `/app` never return `index.html` (R5), so an API typo or a missing route shows as a JSON 404, never as a 200 HTML page that a client might mis-parse.
- **The spike stays off in production** (`SPIKE_ENABLED=false`), so `/spike` is a 404 on the public host.
- **Container user.** The app runs as UID 10001 with read-only code and models, as before. The `docker` group membership of the deploy user is root-equivalent, and the runbook says so (R23).

## Out of scope

- A `linux/arm64` image or any Oracle setup. The host is `amd64`.
- Terraform or any infrastructure-as-code for the VM, Kubernetes, a staging environment, blue-green or zero-downtime deploys. A deploy restarts the single `app` container, with a short gap.
- A monitoring or alerting stack (Prometheus, Grafana, uptime services), log shipping, and Langfuse production tracing (M6, M7).
- Any M4 or M5 work: the LangGraph router, tools, refunds or approvals.
- The M9 items: the waking-up banner, separate production LLM keys and tuned demo limits, the Playwright smoke against the deployed URL, and the TTL check in production logs.
- Removing the 512m report-only smokes in CI. They no longer measure a host. A follow-up can drop them.
- Running migrations automatically from CI or on container start.
- HSTS, CSP and other security response headers.
- Building images on the laptop or the VM. The image is built only in CI.

## Constraints

- **Free.** CLAUDE.md requires everything to be free. The VM size (2 vCPU, 3.8 GB) is not in Azure's always-free VM sizes, so it runs on Azure for Students credit, never pay-as-you-go. ADR-0025 must record the monthly price from Azure's pricing page, the existing $40 monthly budget with alerts at 50/75/100%, the projected credit run-out date, and that the VM is stopped (not converted to pay-as-you-go) when the credit ends. GHCR, GitHub Actions on a public repo, Caddy, Let's Encrypt and Neon free stay free.
- **Memory.** The `app` container's limit is 2 GiB with no swap, the same as the CI gate. The M0b gate peaked at 592 MiB with the reranker on (ADR-0023), and the in-process worker shares the embedder with the chat. The host has 3.8 GB for the OS, Docker, Caddy and the 2 GiB app, plus a 2 GB host swap file as a safety margin.
- **Image.** `linux/amd64` only, built in GitHub Actions and never locally (ADR-0023, CLAUDE.md). The VM runs the byte-identical image CI tested, addressed by SHA.
- **Same origin** (ADR-0024). Pages under `/app`, `SameSite=Lax` cookie, no credentialed CORS.
- **Health contract** (ADR-0023). `/health` always returns 200 with a `db` field, bounded at 4 s overall; connect timeout 10 s (ADR-0025). The deploy check requires `"db":"ok"` within its own timeout, so a slow Neon wake-up is retried rather than rolled back at once.
- **Worker.** `APP_ENV=production` makes the worker run in-process with a 600 s poll (`resolve_worker_defaults`). Uploads wake it at once, so the long poll doesn't delay indexing and doesn't keep Neon awake. No separate worker service.
- **Bash only.** Every script, runbook command and CI step is bash: Git Bash on the laptop, bash on the VM and the runner. Forward slashes and LF endings.
- **Python 3.13 + uv; no new Python dependency is expected.** If one is added, check its cp313 wheels for `win_amd64`, `linux/amd64` and `linux/arm64` (CLAUDE.md).
- **Isolation rule.** No path that reads graph state is added. Tenant scoping and RLS are untouched.

## Open questions

- **Q1** Decided: GHCR with the package set to public; the VM pulls with no credential and no token lives on the VM.
- **Q2** Decided: the worker runs in-process in the `app` container (production default); one shared embedder, everything inside the one 2g limit, no separate worker service.
- **Q3** Decided: production migrations run from the laptop on the feature branch, with the owner URL entered by `read -rs` for that shell only; it never touches the VM or CI, and the image does not gain migrations.
- **Q4** Decided: Azure for Students credit. A $40 monthly Azure budget with alerts at 50/75/100% already exists. Never pay-as-you-go: when the credit runs out, the VM is stopped and the host decision revisited.
