# Design 05: Azure VM deploy

- **Spec:** [spec.md](spec.md)
- **Status:** Approved
- **Date:** 2026-12-24

## Summary

The image gets a third build stage, `spa`. It runs `npm ci && npm run build` on Node 22 and copies only `dist/` to `/opt/spa` in the runtime stage. A new module, `api/spa.py`, serves that directory under `/app` when the new `SPA_DIR` setting points at a built `index.html`. It uses Starlette's `StaticFiles` for `/app/assets`, a small route that returns `index.html` for every other path under `/app`, and a redirect from `/`.

On the VM, one deploy directory, `/opt/supportops`, holds four things: a committed `compose.yaml` (`app` + `caddy`), a `Caddyfile`, a `deploy.sh`, and a non-secret Compose `.env` (domain, image repository, the SHA to run). The secrets live in `/etc/supportops/app.env`, which only the `app` service reads through `env_file:`.

The CI `deploy` job sends one thing over SSH, the commit SHA, to a key whose forced command is `deploy.sh`. The script validates the secrets file, pulls, restarts `app`, checks `/health` inside the container, and rolls back if the check fails. Afterwards the runner checks the public URL.

This is the simplest design that meets the spec:

- no new Python or npm dependency, and no new service
- no test framework beyond pytest. The bash script is tested the way M0b's scripts are, with pytest and a stub `docker` on `PATH`.
- one shell script for both the CI deploy and the manual rollback

## Components and files

Backend paths are relative to `backend/src/supportops/` unless they start with another folder. "VM" means the file is copied by hand to `/opt/supportops/` (R23).

| Component | Responsibility | Files (new or changed) | Requirements |
| --- | --- | --- | --- |
| SPA build stage | Node 22 stage: `npm ci`, `npm run build`. The runtime copies only `dist/` to `/opt/spa` and sets `SPA_DIR=/opt/spa` | `Dockerfile` (changed) | R1, R8 |
| Build context | Allowlist adds the frontend build inputs, then re-excludes `frontend/node_modules`, `frontend/dist` and every `.env*` | `.dockerignore` (changed) | R2 |
| Vite base | `base: '/app/'`, so every built asset URL starts with `/app/`. The proxy and the relative API URLs are unchanged | `frontend/vite.config.ts` (changed) | R3 |
| SPA base check | Fails if any `src`/`href` in `dist/index.html` doesn't start with `/app/` | `scripts/check_spa_base.sh` (new); `scripts/check.sh`, `.github/workflows/ci.yml` `frontend` job (changed) | R3 |
| SPA setting | `spa_dir: Path \| None`, with blank meaning `None` (added to `empty_is_none`) | `config.py`, `.env.example` (changed) | R8, R29 |
| SPA serving | `mount_spa(app, spa_dir)`: an immutable-cached assets mount, an `index.html` fallback route, and a `/` redirect. It is mounted only when `spa_dir/index.html` exists | `api/spa.py` (new); `main.py` (changed) | R4-R8 |
| Compose file | Exactly two services, `app` and `caddy`, with the limits, logging, volumes and `env_file` the spec gives | `deploy/compose.yaml` (new, VM) | R9, R12, R13 |
| Caddyfile | `{$SITE_DOMAIN}` → `reverse_proxy app:10000`, HTTP/1.1 and HTTP/2 only, no `encode`, no `trusted_proxies` | `deploy/Caddyfile` (new, VM) | R10, R11 |
| Deploy script | Validates the SHA, the `.env` and the secrets file; takes a lock; pulls; restarts; checks health in the container; confirms the image; records state; rolls back; prunes | `deploy/deploy.sh` (new, VM) | R14, R17, R18, R20, R25 |
| Env examples | The secrets example (every production key, single-quoted placeholders) and the non-secret Compose `.env` example | `deploy/app.env.example`, `deploy/compose.env.example` (new) | R13, R29 |
| Compose check | `docker compose config` with placeholders, asserted with `jq`. A `compose run … printenv` proves that `$` survives | `scripts/check_compose.sh` (new); `ci.yml` `image` job (changed) | R9, R12, R13 |
| Image checks | New step: no Node, no `node_modules`, `/opt/spa/index.html` present | `ci.yml` `image` job (changed) | R1, R2 |
| CI deploy job | Settings check with a warning, masked host, key and known-hosts files, `ssh <sha>`, public `/health` check, `always()` cleanup. Its own concurrency group; `main` runs are no longer cancelled by the workflow group | `ci.yml` (changed) | R15, R16, R19, R21 |
| Render removal | Delete the Blueprint, the hook step, the `:latest` retag and Render wording; the 2g gate comments now name the VM limit | `render.yaml` (deleted); `ci.yml`, `config.py`, `api/health.py`, `.env.example`, `scripts/smoke_container.sh` comments (changed) | R22 |
| Runbook | VM build, the production database (moved from the README), the deploy key, rehearsal, rollback, migrations before merge, measurements | `docs/runbook-azure-vm.md` (new) | R23-R26, R30, R31 |
| ADR | ADR-0025 written; ADR-0023 status line; ADR-0022 `arm64` line; index | `docs/adr/0025-azure-vm-host.md` (new); `docs/adr/0023-…`, `0022-…`, `docs/adr/README.md` (changed) | R27, R30 |
| Docs | Roadmap (Oracle entry, M9 task), architecture host label and risk row, resume-map row, README (Deploy, dev URL, link to the runbook) | `docs/02-roadmap.md`, `docs/01-architecture.md`, `docs/04-resume-map.md`, `README.md` (changed) | R28 |
| Tests | SPA routes, deploy script with stubs, repo acceptance for this spec, shared bash finder | `backend/tests/unit/test_spa.py`, `test_deploy_script.py`, `test_azure_deploy_repo_acceptance.py`, `backend/tests/support/bash.py` (new) | all |

**Existing tests that must change**

| Test | Why |
| --- | --- |
| `backend/tests/unit/test_render_yaml.py` | Deleted along with `render.yaml` (R22). |
| `test_m0b_repo_acceptance.py`: `test_render_yaml_*`, `test_ci_deploy_runs_after_ci_on_main_with_secret_hook` | Deleted. The deploy job is now covered by the new acceptance file. |
| `test_m0b_repo_acceptance.py`: `test_dockerfile_uses_python313_base` | It asserts that *every* `FROM` is `python:3.13`. It changes to assert that the builder and runtime stages are `python:3.13` and the `spa` stage is `node:22-…`. |
| `test_m0b_repo_acceptance.py`: `test_dockerignore_keeps_path_out_of_build_context` | `frontend/src/main.tsx` moves to the "in context" list. `frontend/dist/index.html` and `frontend/.env.local` join the "out" list. |
| `test_m0b_repo_acceptance.py`: `test_ci_never_prints_secrets` | The `RENDER_DEPLOY_HOOK_URL` regex is replaced by one that forbids `echo`/`printf` of `DEPLOY_SSH_KEY`. |
| `test_m1_repo_acceptance.py`: `test_render_yaml_*` | Deleted. The "no `DATABASE_URL` on the host" rule moves to `deploy.sh` (R14) and its tests. |
| `test_m1_repo_acceptance.py`: `test_readme_explains_the_production_database` | Points at the runbook's "Production database setup" section. The README now only links to it (R24). |
| `test_m0b_scripts_acceptance.py` | `find_bash` moves to `support/bash.py` and is imported from there, so the deploy tests use the same finder. |

ADR-0023's pending T25 tests (`…render_measurements_recorded`, `…render_app_init_seconds_recorded`) keep skipping. Their skip message stays, because ADR-0023's body is not rewritten (R27).

## Interfaces

### Settings (`config.py`)

```python
# Built SPA (index.html + assets/). None = don't serve the SPA (development uses Vite). The image sets /opt/spa.
spa_dir: Path | None = None
```

`"spa_dir"` joins the `empty_is_none` validator list. Without that, `SPA_DIR=` (blank, as in `.env.example`) would become `Path("")`, which is the current directory.

### SPA serving (`api/spa.py`)

```python
SPA_PREFIX = "/app"
INDEX_CACHE_CONTROL = "no-cache"
ASSET_CACHE_CONTROL = "public, max-age=31536000, immutable"

def spa_is_built(spa_dir: Path | None) -> bool:
    """True when spa_dir holds a built index.html; the only condition for serving the SPA (R8)."""

class ImmutableStaticFiles(StaticFiles):
    """StaticFiles that marks every file long-lived: Vite puts a content hash in each asset name (R7)."""
    def file_response(self, *args, **kwargs) -> Response: ...  # super(), then set Cache-Control

def mount_spa(app: FastAPI, spa_dir: Path) -> None:
    """Serve the built SPA under /app, from the same origin as the API (ADR-0024, R4-R7)."""
```

`create_app()` calls `mount_spa` **after** every API router:

```python
if spa_is_built(settings.spa_dir):
    mount_spa(app, settings.spa_dir)
elif settings.spa_dir is not None:
    logger.warning("SPA_DIR is set but has no index.html: the SPA is not served")
```

What `mount_spa` registers, in this order. Starlette matches routes in registration order.

| Method, path | Handler | Response |
| --- | --- | --- |
| `GET`/`HEAD /app/assets/{file}` | `Mount("/app/assets", ImmutableStaticFiles(directory=spa_dir / "assets", check_dir=False))` | 200 with the file and `Cache-Control: public, max-age=31536000, immutable`. A missing file gives 404 `{"detail":"Not Found"}` (JSON, never HTML). `StaticFiles` already rejects `..` traversal. |
| `GET`/`HEAD /app/{path:path}` | `app.api_route(..., methods=["GET", "HEAD"], include_in_schema=False)` | If `path` is in the set of **top-level file names** read from `spa_dir` at startup (for example `favicon.svg`, `index.html`), it returns that file. Otherwise it returns `index.html`. Either way: 200 with `Cache-Control: no-cache`, and `text/html` for the index. The lookup is set membership, never a filesystem path built from the request, so traversal is impossible. |
| `GET`/`HEAD /` | same | `RedirectResponse("/app/", status_code=307)` |
| `GET`/`HEAD /app` | same | `RedirectResponse("/app/", status_code=307)`, registered explicitly |

The rules that follow from this:

- `/app` with no slash is registered explicitly with the same **relative** 307 to `/app/` as `/`. It does not rely on `redirect_slashes`: that builds an absolute URL from the request, and with `--no-proxy-headers` the scheme behind Caddy is `http`, so the browser would be sent to `http://<domain>/app/`. `RedirectResponse` with a path keeps `Location` relative, so the browser stays on HTTPS.
- `POST /app/chat` gets 405 `{"detail":"Method Not Allowed"}`.
- Paths outside `/app` are untouched, so `GET /nope` keeps FastAPI's JSON 404 (R5).
- `HEAD` is listed explicitly because FastAPI's `APIRoute` doesn't add it to a `GET` route. `StaticFiles` handles `HEAD` itself.

### Vite (`frontend/vite.config.ts`)

`base: '/app/'` applies in dev and build ([Vite `base`](https://vite.dev/config/shared-options.html#base)). In dev, Vite's base middleware 302-redirects `/` to `/app/` ([source](https://github.com/vitejs/vite/blob/main/packages/vite/src/node/server/middlewares/base.ts)). The dev URL in the README therefore becomes `http://localhost:5173/app/`. API calls already use absolute paths (`/orders`, `/chat/...`), which `base` doesn't rewrite, and the proxy entries stay as they are. `/favicon.svg` in `index.html` is a `public/` file, which Vite rewrites to `/app/favicon.svg` at build. `BrowserRouter` gets no `basename`: the routes already carry `/app`.

### Dockerfile

```dockerfile
FROM node:22-bookworm-slim AS spa
WORKDIR /spa
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build
# ... builder unchanged ...
# runtime, after the venv and models:
COPY --from=spa /spa/dist /opt/spa
ENV ... SPA_DIR=/opt/spa
```

`/opt/spa` is owned by root and world-readable, like the venv, and it sits outside `/app`, so the "no `frontend/` in `/app`" check stays valid. There is still no `HEALTHCHECK`.

### `.dockerignore` additions (after the existing allowlist)

```
!frontend/package.json
!frontend/package-lock.json
!frontend/index.html
!frontend/vite.config.ts
!frontend/tsconfig*.json
!frontend/src/**
!frontend/public/**
frontend/node_modules
frontend/dist
**/.env*
```

### `deploy/compose.yaml`

```yaml
name: supportops
x-logging: &logging
  driver: json-file
  options: { max-size: "10m", max-file: "3" }
services:
  app:
    image: ${IMAGE_REPO:?set IMAGE_REPO in .env}:${APP_SHA:?set APP_SHA in .env}
    env_file:
      - path: ${APP_ENV_FILE:-/etc/supportops/app.env}
    mem_limit: 2g
    memswap_limit: 2g
    restart: unless-stopped
    logging: *logging
  caddy:
    image: caddy:2.11.<patch>      # exact tag from Docker Hub's official `caddy` page at build time
    ports: ["80:80", "443:443"]
    volumes: [./Caddyfile:/etc/caddy/Caddyfile:ro, caddy_data:/data, caddy_config:/config]
    environment:
      SITE_DOMAIN: ${SITE_DOMAIN:?set SITE_DOMAIN in .env}
    restart: unless-stopped
    logging: *logging
volumes: { caddy_data: {}, caddy_config: {} }
```

`app` has no `ports`, `healthcheck` or `depends_on`, and `caddy` has no `env_file`.

### `deploy/Caddyfile`

```
{
	servers {
		protocols h1 h2
	}
}
{$SITE_DOMAIN} {
	reverse_proxy app:10000
}
```

- No `encode`, `flush_interval` or `trusted_proxies`. Caddy flushes `text/event-stream` responses immediately ([reverse_proxy docs](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)).
- `h1 h2` only: the security group opens TCP 443 only, so Caddy must not advertise HTTP/3 over UDP.

### Files on the VM

| Path | Owner, mode | Content |
| --- | --- | --- |
| `/opt/supportops/compose.yaml`, `Caddyfile`, `deploy.sh` | deploy user, `644` (`deploy.sh` is run with `bash`) | copied from the repo's `deploy/`: `scp` to `azureuser`'s home, then `sudo install -o deploy -g deploy -m 644 <file> /opt/supportops/` |
| `/opt/supportops/.env` | deploy user, `644` | **Non-secret.** Compose reads it for interpolation. It holds exactly `SITE_DOMAIN=`, `IMAGE_REPO=ghcr.io/<owner>/supportops` and `APP_SHA=`, and `deploy.sh` rewrites `APP_SHA`. Copied from `deploy/compose.env.example`. |
| `/opt/supportops/state/current`, `state/previous` | deploy user | one SHA each, written only after a healthy deploy |
| `/opt/supportops/deploy.lock/` | deploy user | exists only while a deploy runs |
| `/etc/supportops/app.env` | deploy user, `600` (directory `700`) | **Secrets** (R13), single-quoted |

The non-secret values (R13) therefore live in the Compose project's own `.env`. A manual `docker compose logs app` or `exec` works with no extra flags, and Caddy receives only `SITE_DOMAIN`.

### Runbook conventions (`docs/runbook-azure-vm.md`)

- **Every VM command names its user.** The runbook labels each block `as azureuser` (the Azure admin user, with `sudo`) or `as deploy` (the non-root deploy user that owns `/opt/supportops` and `/etc/supportops/app.env`). `app.env` is `600` owned by `deploy` in a `700` directory, and Compose reads `env_file` on the client side, so every `docker compose` command, manual deploy and rollback runs as `deploy`. From an `azureuser` login that is `sudo -u deploy bash /opt/supportops/deploy.sh <sha>` and `sudo -u deploy docker compose --project-directory /opt/supportops <cmd>`. Package installs, swap, `sshd`, `unattended-upgrades` and reboots run as `azureuser` with `sudo`.
- **Copying files to the VM.** `azureuser` can't write into `/opt/supportops`, which `deploy` owns. So the runbook copies in two steps: `scp deploy/compose.yaml deploy/Caddyfile deploy/deploy.sh azureuser@<host>:~/` from the laptop, then, as `azureuser`, `sudo install -o deploy -g deploy -m 644 ~/compose.yaml ~/Caddyfile ~/deploy.sh /opt/supportops/`. The `sha256sum` check (R23) compares the files in `/opt/supportops/`.
- **A new Caddyfile needs a restart.** The Caddyfile is a bind mount, and `docker compose up -d caddy` does not recreate an unchanged container, so it never loads the edited file. After copying a new Caddyfile: `sudo -u deploy docker compose --project-directory /opt/supportops restart caddy`, then check the public `/health` from the laptop with the AC11 `curl` command.
- **If SSH drops mid-deploy.** The script may have stopped at any step. The runbook says to check the running SHA (`sudo -u deploy docker compose --project-directory /opt/supportops ps --format '{{.Image}}'` and `cat /opt/supportops/state/current`), remove a stale `deploy.lock/` only once `ps` shows no running `deploy.sh`, then rerun the CI deploy job (or `deploy.sh <sha>` by hand). The script is safe to rerun for the same SHA.

### `deploy/deploy.sh`

```
Usage:  bash deploy.sh <40-hex-sha>      (by hand on the VM: deploy or roll back)
        ssh <key> <user>@<host> <sha>    (CI; forced command, SHA read from SSH_ORIGINAL_COMMAND)
Input:  SHA = $SSH_ORIGINAL_COMMAND if set, else $1. It must match ^[0-9a-f]{40}$ exactly.
        The value is never evaluated, only compared and passed as an argument.
Env (defaults; sshd passes no user environment, so CI can't override them):
  DEPLOY_DIR               directory of the script          (tests: a temp dir)
  APP_ENV_FILE             /etc/supportops/app.env          (exported so Compose uses the same path)
  HEALTH_TIMEOUT_SECONDS   90
  HEALTH_INTERVAL_SECONDS  3
Exit codes:
  0  deployed and healthy (prints "deployed <sha>")
  2  bad or missing SHA
  3  .env or secrets file refused (prints offending/missing KEY NAMES only, never values)
  4  pull failed; nothing touched
  5  new SHA unhealthy or wrong image; rolled back, previous SHA healthy and its image confirmed
     running ("rolled back to <prev>")
  6  new SHA unhealthy and no previous SHA, or the rollback is unhealthy or not running its
     image; app left in place
  7  another deploy holds the lock
  8  app healthy and recorded, but `docker compose up -d caddy` failed
```

Functions:

- `read_sha`
- `cd "$DEPLOY_DIR"` right after `read_sha`, before the lock and before any `docker compose` call (Flow step 4)
- `check_compose_env`: only the three keys are allowed; `IMAGE_REPO` must match `^ghcr\.io/[a-z0-9._-]+/supportops$`.
- `check_secrets_file` (R14):
  - Each line is parsed the way Compose's env-file format is: leading whitespace is trimmed, blank lines and `#` lines are skipped, and an optional `export ` prefix is stripped.
  - The key is the text before `=`, or the whole line when there is no `=`. Keys are compared **upper-cased**, because pydantic-settings reads env names case-insensitively.
  - The value is unquoted for `'…'` and `"…"`. Unquoted values have a ` #` inline comment cut off and are then trimmed.
  - Refused keys: `DATABASE_URL`, `^TEST_.*DATABASE_URL$`, `SEED_ADMIN_PASSWORD`.
  - Required: `APP_DATABASE_URL`, `JWT_SECRET` and `IP_HASH_SECRET` are non-empty, `TRUSTED_PROXY_COUNT` equals `1`, and `SPIKE_ENABLED` lower-cased equals `false`. The last occurrence of a key wins, as in Compose.
  - Refused placeholder: any value that still contains `REPLACE_ME` (the placeholder in `deploy/app.env.example`), reported as `placeholder left in <KEY>` (amended during build). A forgotten `GROQ_API_KEY` would otherwise deploy as healthy, because `/health` never calls the LLM, and every chat would fail.
- `set_app_sha`: writes `.env.tmp`, then `mv`.
- `wait_healthy`
- `running_image`
- `prune_images`: removes only `$IMAGE_REPO` tags that are 40-hex SHAs (other than current and previous). Tags that aren't SHAs (or `<none>`) were not made by `deploy.sh`, so it leaves them alone (amended during build).

Health probe, run inside the container (the image has no `curl`; `python:3.13-slim` doesn't ship it):

```bash
docker compose exec -T app python -c 'import json,urllib.request as u
r=u.urlopen("http://127.0.0.1:10000/health",timeout=6); b=json.load(r); print(json.dumps(b))
raise SystemExit(0 if r.status==200 and b.get("status")=="ok" and b.get("db")=="ok" else 1)'
```

The 6 s per-request timeout sits above `/health`'s own 4 s bound. An exception (connection refused while the app starts) exits non-zero, so the probe is tried again.

Image check: `docker inspect -f '{{.Config.Image}}' "$(docker compose ps -q app)"` must equal `$IMAGE_REPO:$sha`.

### CI deploy job (`ci.yml`)

- **Workflow concurrency:** `cancel-in-progress: ${{ github.ref != 'refs/heads/main' }}`. PR and branch runs still cancel older runs, but a `main` run, and with it a running deploy, is never cancelled ([GitHub: control workflow concurrency](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)). The R15 wording "not in the workflow-wide cancel group" is met this way, because a job-level group alone can't stop a workflow-level cancel.
- **Job:**
  - `needs: [backend, frontend, image]`
  - `if: github.event_name == 'push' && github.ref == 'refs/heads/main'`
  - `concurrency: { group: deploy-production, cancel-in-progress: false }`
  - `permissions: { contents: read }`; `packages: write` is no longer needed
  - no checkout
- **Steps:**
  1. **Check deploy settings.** The step's `env` holds the five settings. It lists the empty ones and, if any are missing, prints `::warning::Deploy skipped: not set: <names>` and writes `ready=false` to `$GITHUB_OUTPUT`. Otherwise it writes `ready=true`. `DEPLOY_HOST` is a secret (Decided Q1), so Actions masks it in every log line without an `::add-mask::` step. Every later step has `if: steps.settings.outputs.ready == 'true'`.
  2. **Write SSH files.** `umask 077`, then `printf '%s\n'` the key to `$RUNNER_TEMP/deploy_key` and the known-hosts line to `$RUNNER_TEMP/known_hosts`, both `chmod 600`.
  3. **Deploy.** `ssh -T -i "$RUNNER_TEMP/deploy_key" -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$RUNNER_TEMP/known_hosts" -o ConnectTimeout=20 -o ServerAliveInterval=15 "$DEPLOY_USER@$DEPLOY_HOST" "$GITHUB_SHA"`. No `-v`, `ssh-keyscan` or `StrictHostKeyChecking=no`. It prints `sha=$GITHUB_SHA` and the script's exit code.
  4. **Public health.** Up to 12 tries, 5 s apart (the first certificate can take a moment). Each try is `curl -sS --max-time 10 -o "$RUNNER_TEMP/health.json" -w '%{http_code}' "$PUBLIC_BASE_URL/health"`. It prints the code and the body and requires 200 plus `"db":"ok"`. Failure fails the job and doesn't roll back (R19).
  5. **Remove SSH files** (`if: always()`): `rm -f` both files.

`vars.*` and `secrets.*` are only ever read through `env:`, never written inline in `run:`, so the script text that Actions prints holds no values.

### `scripts/check_compose.sh <image>` (image job, after the build)

1. Writes a temp secrets file with `JWT_SECRET='ab$cd'` and the other required keys.
2. Renders the file **twice** with `IMAGE_REPO=supportops APP_SHA=ci SITE_DOMAIN=example.test APP_ENV_FILE=<tmp>` (amended during build): `docker compose -f deploy/compose.yaml config --format json` (resolved) and the same with `--no-env-resolution` (unresolved). Why: `docker compose config` merges each `env_file` into `environment` and drops the `env_file` key (and prints `$` as `$$`), so the resolved render alone can't show that `app` reads its secrets through `env_file`. This was seen by running `docker compose config` locally (Compose v5.1.4; it parses files only, no daemon).
3. Asserts with `jq`:
   - resolved: exactly two services
   - resolved, for `app`: `mem_limit` and `memswap_limit` are 2 GiB (accepting the byte form `"2147483648"` that `config` prints), `restart: unless-stopped`, no `ports`, no `healthcheck`, and an image equal to `$IMAGE_REPO:$APP_SHA` that doesn't end in `:latest`
   - unresolved, for `app`: `env_file` paths are exactly `[$APP_ENV_FILE]`; for `caddy`: no `env_file`
   - resolved, for `caddy`: published ports exactly 80 and 443, named volumes on `/data` and `/config`, and `environment` keys exactly `[SITE_DOMAIN]` (so no secret reached it)
   - resolved: the logging options on both services
4. Runs `docker compose … run --rm --no-deps app printenv JWT_SECRET` and requires exactly `ab$cd`. This checks the container's real environment, so it doesn't depend on how `config` escapes `$`.

### Test harness for `deploy.sh`

The harness is pytest plus `subprocess`, like `test_m0b_scripts_acceptance.py`. There is no bats, so no new dependency. CI's `backend` job already runs it on Linux bash, and Git Bash runs it locally.

Each test builds a temp `DEPLOY_DIR` with a `.env`, an optional `state/`, and an `APP_ENV_FILE`. It puts two stubs on `PATH`, and each stub appends its working directory (`$PWD`) and its argv to `$STUB_LOG`:

- **`docker`:**
  - `pull` exits `$STUB_PULL_EXIT`.
  - It keeps the SHA of the running app container in `$STUB_RUNNING` (amended during build). Only a successful `compose … up -d app` changes it (to `APP_SHA` from `.env`), so a failed `up` leaves the old container running, as on the VM.
  - `compose … up -d app` exits 1 when `APP_SHA` in `.env` equals `$STUB_UP_FAIL_SHA`.
  - `compose … exec -T app …` prints `{"status":"ok","db":"ok"}` and exits 0, unless the running SHA equals `$STUB_UNHEALTHY_SHA`. In that case it prints `"db":"error"` and exits 1.
  - `compose … ps -q app` prints `stub-app`.
  - `inspect` prints `$IMAGE_REPO:<running SHA>`, or `$IMAGE_REPO:wrong-image` while the running SHA equals `$STUB_WRONG_IMAGE_SHA`.
  - `image ls` prints `$STUB_IMAGES`.
  - Everything else exits 0.
- **`curl`:** exits 1. Any call is a test failure (the script must never use the public URL).

`HEALTH_TIMEOUT_SECONDS=2` and `HEALTH_INTERVAL_SECONDS=1` keep the tests fast.

The tests run the script with a working directory **other than** `DEPLOY_DIR` (a separate temp dir, like the deploy user's home under the forced command). One test checks that every `docker compose` line in `$STUB_LOG` was logged from `DEPLOY_DIR`.

## Data changes

None. There is no migration and no table change. The Neon `prod` branch gets the existing migrations from the laptop (R24), as the README already describes. That section moves to the runbook.

## Flow

```mermaid
sequenceDiagram
    participant CI as CI deploy job
    participant VM as sshd (forced command)
    participant D as deploy.sh
    participant DK as docker / compose
    participant A as app container
    participant Pub as https://domain (Caddy)
    CI->>CI: settings present? (else warning, exit 0)
    CI->>VM: ssh -o StrictHostKeyChecking=yes ... <sha>
    VM->>D: bash deploy.sh (SSH_ORIGINAL_COMMAND=<sha>)
    D->>D: validate SHA, lock, check .env + app.env
    D->>DK: docker pull repo:<sha>
    D->>D: prev = state/current
    D->>DK: APP_SHA=<sha> in .env; compose up -d app
    loop until 90 s
        D->>A: compose exec -T app python urllib /health
    end
    D->>DK: inspect image == repo:<sha>
    D->>D: state/previous = prev; state/current = sha
    D->>DK: compose up -d caddy; prune old images
    D-->>CI: exit 0
    CI->>Pub: GET /health (retry up to 60 s)
    Pub-->>CI: 200 {"status":"ok","db":"ok"}
```

1. The CI settings step finds a missing setting. It warns with the names only, the job ends green, and the VM is never contacted.
2. `ssh` refuses an unknown or changed host key (strict checking). The job fails and nothing runs on the VM.
3. `deploy.sh` reads the SHA. If it isn't `^[0-9a-f]{40}$` (including no command at all, `id`, or `<sha>; rm -rf /`), it exits 2 before touching anything.
4. It runs `cd "$DEPLOY_DIR"` before anything else that touches files or `docker`. The forced command starts in the deploy user's home, and Compose looks for `compose.yaml` and `.env` in the current directory, so without the `cd` it would find neither. Then it takes the lock (`mkdir deploy.lock`), or exits 7. A `trap` removes the lock on any exit.
5. It checks `.env` (allowed keys and the repository pattern) and the secrets file (R14), or exits 3. `docker` hasn't been called yet.
6. `docker pull`. On failure it exits 4, and the running stack is untouched.
7. It sets `prev` from `state/current`, which is empty on the first deploy (a file that doesn't hold a valid SHA counts as empty). If the new SHA equals `prev`, it is a redeploy, and `previous` is left unchanged at step 10. A redeploy has **no rollback target**: rolling back to the SHA that just failed would only repeat the failure (amended during build).
8. It writes `APP_SHA=<sha>` into `.env`, then runs `docker compose up -d app`. Compose recreates the container. A short gap is accepted (out of scope).
9. It probes health every 3 s for up to 90 s, then checks the image. If either fails:
   - **with `prev`:** it writes `APP_SHA=<prev>`, runs `compose up -d app`, and waits again (same timeout). Healthy **and** running `$IMAGE_REPO:<prev>` (the same image check as the deploy; amended during build): prints `rolled back to <prev>` and exits 5. Otherwise it prints `rollback to <prev> also unhealthy or not running` and exits 6. The image check matters when the rollback's `compose up` fails: the new container keeps running, may answer health, and health alone would report a rollback that never happened. The state files are unchanged either way, so they still name the last good SHA.
   - **without `prev`, or when the new SHA equals `prev` (an unhealthy redeploy):** it exits 6 with no `down` or `rm`, so `docker compose logs app` shows why. It never prints "rolled back" for a restart of the same SHA.
10. It writes `state/previous` (the old current, unless this was a redeploy) and `state/current` (the new SHA), each through a temp file and `mv`.
11. It runs `docker compose up -d caddy`, which is idempotent and starts Caddy on the first deploy. If that fails, it exits 8 with no rollback, because the app is healthy.
12. It prunes every `$IMAGE_REPO` tag that is a 40-hex SHA, other than current and previous, with `|| true`, so a prune failure never fails a deploy. Other tags are left alone.
13. The CI public check runs. A failure (DNS, certificate, Caddy) fails the job without a rollback.

A manual rollback (R25), from an `azureuser` login, is `sudo -u deploy bash /opt/supportops/deploy.sh "$(sudo -u deploy cat /opt/supportops/state/previous)"`, the same path as above.

## Error handling

| Failure | What the user sees | What is logged |
| --- | --- | --- |
| Deploy settings unset | Job green with a warning | `::warning::Deploy skipped: not set: DEPLOY_HOST, …` (names only) |
| Host key mismatch | Job red, nothing deployed | ssh's "Host key verification failed" (host masked) |
| Bad SHA / no command / shell login attempt | Connection closes, exit 2 | `deploy: refused: expected a 40-character lowercase hex SHA` (the input is not echoed) |
| Secrets file has a forbidden key, misses a required one, or still holds `REPLACE_ME` | Job red (exit 3), site unchanged | `deploy: app.env refused: forbidden DATABASE_URL; missing TRUSTED_PROXY_COUNT=1; placeholder left in GROQ_API_KEY` (key names only) |
| Pull fails (package private, typo, network) | Job red (exit 4), site unchanged | `docker pull` error text and `deploy: pull failed, nothing changed` |
| New image unhealthy or wrong image | Short outage, then the old version is back; job red (exit 5) | each probe's JSON or error, then `rolled back to <prev>` |
| Rollback also unhealthy or not running its image (its `up` failed), or first deploy unhealthy | Site down or still on the new SHA; job red (exit 6) | `… also unhealthy or not running` / `no previous SHA; app left for docker compose logs app` |
| Second deploy while one runs | Job red (exit 7) | `deploy: another deploy holds /opt/supportops/deploy.lock` |
| Caddy won't start | App healthy but not public; job red (exit 8) | `docker compose up caddy` output |
| Public check fails (DNS, TLS) | Job red, no rollback | HTTP code and body per try |
| `SPA_DIR` set but no `index.html` | `/app/*` gives 404; API fine | one startup warning |
| Neon cold | Probe retries until `"db":"ok"` within 90 s | each probe's `"db":"error"` JSON |

The lock is a directory, not `flock`, so the same script runs in Git Bash for the tests. If `kill -9` leaves a stale lock, the runbook says to remove it once `ps` shows no running `deploy.sh`.

## Security, privacy and isolation

- **Deploy key, one action (R17).** The `authorized_keys` line is `restrict,command="/usr/bin/bash /opt/supportops/deploy.sh" ssh-ed25519 … supportops-ci`. `restrict` turns off forwarding, the PTY and `~/.ssh/rc`. The forced command ignores the client's command, and the script only reads `SSH_ORIGINAL_COMMAND` through a full-match regex.
- **No injected environment.** `PermitUserEnvironment` stays at its default `no`, so CI can't set `DEPLOY_DIR` or `APP_ENV_FILE` for the forced command.
- **Pinned host (R16).** `StrictHostKeyChecking=yes` with `UserKnownHostsFile` written from the secret. The runbook gets the line once from the laptop and compares it with the VM's own `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` fingerprint, so the pinned key isn't taken on trust.
- **Secrets stay on the VM (R13, R14).**
  - `/etc/supportops/app.env` is `600`, reached only through `app`'s `env_file:`.
  - It is never passed as `--env-file`, and it isn't the project's `.env`, so Compose never interpolates it and Caddy never sees it.
  - In the repo, `.gitignore` ignores `*.env` except `*.env.example` (amended during build), so a real `app.env` copied next to `deploy/app.env.example` can't be committed. Before, only `.env` and `.env.*` were ignored.
  - `deploy.sh` refuses the owner URL, test URLs and the seed password before any `docker` call. It also refuses any key in `.env` other than the three non-secret ones, so a secret pasted into the wrong file stops the deploy.
- **Logs (R21).**
  - The key file is `600` and deleted in an `always()` step, and `ssh` runs without `-v`.
  - `DEPLOY_HOST` is a secret (Decided Q1), so Actions masks it everywhere with no `::add-mask::` step. Values reach `run:` only through `env:`.
  - `deploy.sh` prints SHAs, step names, key names and health JSON, never values.
- **Least-privilege database.** The API still gets only `APP_DATABASE_URL`. Migrations run from the laptop with `read -rs` (runbook). No query, RLS policy or ownership guard changes.
- **Real client IP (R11).** Caddy ignores incoming `X-Forwarded-*` values from untrusted clients and writes the header from the connection. With `TRUSTED_PROXY_COUNT=1`, `client_ip()` takes the right-most entry, which is Caddy's, so the result is correct whether Caddy replaces or appends. There is no code change.
- **Exposure (R12).** Only `caddy` publishes ports. The security group allows TCP 22/80/443. The runbook states that Docker bypasses `ufw`.
- **SPA can't mask the API (R5).** The fallback route covers only `/app/{path}`. Missing assets are a JSON 404, and the file lookup is a set of names fixed at startup, so `..` can't reach outside `SPA_DIR`.
- **Container user.** UID 10001 as before, and `/opt/spa` is read-only to it.

## Test strategy

| Acceptance criterion | Test type (unit, integration, e2e) | What it checks |
| --- | --- | --- |
| AC1 | CI (image job step) | `docker run … sh -c 'test ! -d /app/frontend && ! command -v node && test -z "$(find / -name node_modules -type d 2>/dev/null)" && test -f /opt/spa/index.html'` |
| AC2 | unit (`test_m0b_repo_acceptance` dockerignore params) + AC1 step | `frontend/node_modules/...`, `frontend/dist/...`, `frontend/.env.local` are ignored; `frontend/src/main.tsx` and `frontend/package-lock.json` are in the context; the image check finds no `node_modules` |
| AC3 | CI (`frontend` job) + `scripts/check.sh` | `bash scripts/check_spa_base.sh frontend/dist`: every `src=`/`href=` in `index.html` starts with `/app/` |
| AC4 | unit (`test_spa.py`, temp `index.html`, `assets/app-abc123.js`, `favicon.svg`) | `/app/chat`, `/app/orders`, `/app/anything/deep` → 200 `text/html` with the index body; `/app/assets/app-abc123.js` → that file; `/app/assets/missing.js` → 404, not HTML; `HEAD /app/chat` → 200; `/app/..%2f..%2fpyproject.toml` → the index body, never another file |
| AC5 | unit (`test_spa.py`) | `/nope` and `/orders/does-not-exist-route/x` → JSON 404; `POST /app/chat` → 405, not the index body; parametrised over every method and path in the app's OpenAPI schema (outside `/app`, path parameters filled with a sample value): the request is sent to an app without `SPA_DIR` and one with it, both with no database and no cookies, and the two responses must have the same status code and content type, and neither is the index body. Behavioural rather than endpoint introspection because FastAPI 0.165 wraps included routers in a private `_IncludedRouter` whose `matches()` returns an empty scope, so `app.routes` no longer lists the `APIRoute`s and comparing endpoints would depend on private internals. The OpenAPI schema is public, and each route answers from its own checks (401, 403, 422) before any database call, so the same answer means the same route handled it |
| AC6 | unit | `GET /` and `GET /app` (no redirect following) → 307, `Location` exactly `/app/` (relative, no scheme or host) |
| AC7 | unit | index responses have `Cache-Control: no-cache`; the asset has a header containing `immutable` |
| AC8 | unit + repo grep | `SPA_DIR` unset, blank, or pointing at a missing dir: app starts, `/health` 200, `/app/chat` 404; `SPA_DIR` is in `.env.example` (existing every-setting test) |
| AC9 | CI (`scripts/check_compose.sh` in the image job) | the `jq` assertions above, and `printenv JWT_SECRET` prints `ab$cd` |
| AC10 | manual on the VM (runbook checklist) | `docker inspect` memory pair `2147483648 2147483648`; `sudo ss -tlnp` |
| AC11 | manual from the laptop (runbook script) | `curl -sS -o /dev/null -w '%{http_code}\n' https://<domain>/health` prints `200` with no `-k` (not `curl -I`: `HEAD` gets 405 from the `GET`-only `/health`); a `curl -N` chat script printing timestamped SSE events |
| AC12 | manual from the laptop (runbook script) | `DEMO_CUSTOMERS_PER_HOUR + 1` demo logins with forged `X-Forwarded-For` values; the last one gets 429 |
| AC13 | unit (`test_azure_deploy_repo_acceptance.py`) + manual `stat` | no tracked real env file; `deploy/app.env.example` matches no `neon\.tech\|gsk_\|AIza`; every value there is single-quoted |
| AC14 | unit (`test_deploy_script.py`) | each forbidden key unquoted, single-quoted and double-quoted, plus a lower-case `database_url`, `export DATABASE_URL=…`, missing `TRUSTED_PROXY_COUNT`, `TRUSTED_PROXY_COUNT='2'`: exit 3 and the stub log has no `pull` or `compose up`; a valid file with all values single-quoted and a `# DATABASE_URL=…` comment line passes; `deploy/app.env.example` itself passes |
| AC15 | unit (repo acceptance) | `deploy` job `needs`, the `main` condition, `concurrency` with `cancel-in-progress: false`, workflow `cancel-in-progress` excludes `main`; `render.yaml` is gone; no `render` in `.github/`; no `:latest` |
| AC16 | unit (repo acceptance) + PR run | settings step prints `::warning::` and `exit 0`; ssh has `StrictHostKeyChecking=yes` and `UserKnownHostsFile`; no `ssh-keyscan` or `StrictHostKeyChecking=no` |
| AC17 | unit (`test_deploy_script.py`) + manual on the VM | `abc`, 39 characters, upper-case hex, `<sha>; rm -rf /`, empty and unset → exit 2 and the stub log is empty; on the VM, `ssh … 'id'` and `ssh …` with no command fail |
| AC18 | unit (`test_deploy_script.py`) | pull fail → 4, no `compose up`; unhealthy new SHA → `compose up` again with the previous SHA, exit 5, state unchanged; image override → exit 5; healthy → exit 0, `state/current` = sha and `state/previous` = old; every probe is `compose … exec -T app`, and the stub `curl` is never called; no previous + unhealthy → exit 6 with no `down` or `rm` in the log; redeploying the current SHA keeps `previous`; lock held → exit 7; started from another directory, every logged `docker compose` call ran in `DEPLOY_DIR` |
| AC19 | after merge, manual | deploy job log shows the SHA, the health JSON and the public 200; `docker inspect` image ends with the SHA |
| AC20 | unit (prune: only current and previous survive `image rm`) + after merge on the VM | `docker image ls` after two deploys |
| AC21 | unit (repo acceptance: `always()` cleanup step, no `-v`, no `echo $DEPLOY_SSH_KEY`) + after-merge log search | log search for `BEGIN OPENSSH`, the host and the env values |
| AC22, AC29, AC30, AC23 (before merge) | manual on the VM, following the runbook | swap, unattended-upgrades, sshd, reboot, `sha256sum` match, rehearsal SHA `12acc36…`, `"db":"ok"` |
| AC23 (after merge), AC24, AC28 | manual after merge | sample orders and indexed documents; rollback and roll forward; measurements table in ADR-0025 |
| AC25, AC26, AC27 | unit (repo acceptance) | runbook "Migrations before merge" has `upgrade head`, `read -rs`, the head check and the README link; ADR-0025 with "Supersedes: ADR-0023 (host decision)"; ADR-0023 has the new status line; index row 0025; ADR-0022 no longer has "`arm64` added with an Oracle switch"; roadmap and resume-map wording |

The deploy tests skip without bash, like M0b's script tests. CI always has bash.

## Alternatives considered

1. **Caddy serves the SPA files itself (`file_server`).** Rejected for three reasons:
   - The SPA would be a second artifact on the VM, outside the tested image.
   - It contradicts ADR-0024, which has FastAPI serve the SPA from the same origin.
   - The fallback and cache rules would live in a Caddyfile that has no unit tests.
2. **Pull-based deploys (Watchtower, or a timer polling GHCR `:latest`).** Rejected for three reasons:
   - The VM would need a moving tag that CI doesn't control.
   - CI couldn't report the outcome.
   - There is no health-gated rollback to a known previous SHA.

   The push over a forced-command key keeps one exact SHA per run, and the result shows in CI.

## Risks and constraints

- **Memory.** The 2 GiB `app` limit against the M0b gate peak of 592 MiB (reranker on) leaves wide headroom. `ONNX_THREADS=2` in production versus 1 in the unchanged CI smoke adds a little per-thread memory. R30 measures it on the VM. The host's 3.8 GB plus 2 GB swap covers the OS, Docker and Caddy (tens of MiB).
- **Neon wake-up during a deploy.** The 90 s probe window covers a cold `prod` compute. The cost of the gap is one restart plus a rollback window of at most about 3 minutes on a bad image.
- **Let's Encrypt limits.** Certificates live on the `caddy_data` volume. The runbook warns never to `docker compose down -v` and to fix DNS **before** the first start, so failed issuances don't pile up.
- **The GHCR package must be public.** Until it is, the pull fails with exit 4 and nothing changes. The runbook makes this a first-push step.
- **Disk (27 GB).** Two app images (about 360 MiB uncompressed each, plus the new SPA layer), Caddy, and logs capped at 30 MiB per service. Pruning runs on every deploy.
- **Cost.** Azure for Students credit, guarded by the existing $40 budget and alerts. ADR-0025 records the price and the run-out date.
- **Compose rendering details.** The exact form of `mem_limit` in `config --format json` (bytes) and the pinned Caddy patch tag are checked on the runner and on Docker Hub during `/build`. The `printenv` check makes the `$` test independent of `config` escaping.
- **Vite dev proxy with `base`.** The proxy entries are expected to match before the base middleware. A manual dev check (login, orders, chat at `http://localhost:5173/app/`) is a task.
- **CLAUDE.md still names Render and the `arm64` wheel rule for Oracle.** Its "Deploy" line is the author's to update (spec, Depends on). `check_wheels.sh` keeps checking `arm64`, which costs nothing.

## ADRs needed

- **ADR-0025: Azure VM host** (required by the spec, R27). It also records the design-level choices listed here, so none of them needs an ADR of its own:
  - Compose with Caddy
  - a push deploy over a forced-command SSH key
  - the in-container health gate with automatic rollback to the previous SHA
  - the SHA state files and the non-secret project `.env`
- None beyond that. Serving the SPA from FastAPI is already ADR-0024. ADR-0022 and ADR-0023 get only the revised lines the spec lists.

## Open questions

- **Q1** Decided: `DEPLOY_HOST` is stored as an Actions **secret**, not a variable, so Actions masks it everywhere and AC21 holds. R16's table in the spec is amended to match.
