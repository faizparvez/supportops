# SupportOps API image (linux/amd64). Built and smoke-tested in CI (image job); never built locally.
#
# Three stages: `spa` builds the React app; the builder installs the locked dependencies and
# downloads the models; the runtime stage copies only the venv, the models and the built SPA, so
# Node, node_modules, uv, caches and build files stay out of the image.
# Layer order is chosen for the cache: dependencies, then models, then source. Editing the app code
# reruns only the last builder step, never the model download.

# ---------- spa ----------
# Only dist/ leaves this stage (spec 05, R1). The lockfile is copied first, so `npm ci` is cached
# until the dependencies change.
FROM node:22-bookworm-slim AS spa
WORKDIR /spa
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------- builder ----------
FROM python:3.13-slim-bookworm AS builder

# Pinned uv binary (same minor as local dev) instead of `pip install uv`.
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /uvx /bin/

# Compile .pyc now (faster startup), copy instead of hard-linking out of the uv cache, never
# download a different Python (use the base image's), and put the venv at a fixed path.
# The venv lives in /opt, outside WORKDIR /app, so a `venv/` inside /app can only have leaked in
# from the build context (CI checks for that). Both stages use the same path: a venv's scripts
# hard-code it in their shebangs.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

# 1. Dependencies only (uv_build reads README.md because pyproject's `readme` names it).
#    --no-default-groups drops the dev group; --no-install-project skips our own package for now.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-default-groups --no-install-project --no-editable

# 2. Models baked into the image, so the container never downloads at startup (HF_HUB_OFFLINE=1).
#    This layer depends only on the lockfile and the script, not on the app source.
COPY scripts/download_models.sh scripts/download_models.sh
RUN MODELS_DIR=/app/.models PYTHON=/opt/venv/bin/python bash scripts/download_models.sh

# 3. The app itself, installed as a normal (non-editable) package into the venv.
COPY backend/src backend/src
RUN uv sync --locked --no-default-groups --no-editable

# ---------- runtime ----------
# Same base image as the builder, so the venv's interpreter path (/usr/local/bin/python3.13) exists.
FROM python:3.13-slim-bookworm

# Stated again: a stage does not inherit WORKDIR from another stage.
WORKDIR /app

# Fixed non-root UID, so the CI check `id -u` != 0 is stable.
# With a home directory (/home/app, outside /app): libraries that cache per user need a writable
# place. Presidio's email recognizer uses tldextract, which caches the public suffix list in
# TLDEXTRACT_CACHE (set below); without it, it warns "unable to cache" on every start.
RUN useradd --uid 10001 --create-home --home-dir /home/app --shell /usr/sbin/nologin app

# No --chown: code and models stay owned by root and world-readable, so the server (UID 10001)
# can load them but never rewrite them. Its only writable place is /home/app (tldextract cache).
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app/.models /app/.models
# The built SPA, served by the API under /app (api/spa.py). Outside /app, so the CI check that no
# frontend/ source reached /app stays meaningful; root-owned and read-only to the server.
COPY --from=spa /spa/dist /opt/spa

# Declared last: a new commit SHA only changes the layers below, not the cached ones above.
ARG GIT_SHA
# APP_ENV=production: a host that forgets APP_ENV gets the safe settings (Secure cookies, required
# secrets, no localhost CORS), never the development ones (SR1). Local runs opt in via .env.
ENV PATH=/opt/venv/bin:$PATH \
    APP_ENV=production \
    MODELS_DIR=/app/.models \
    SPA_DIR=/opt/spa \
    HF_HUB_OFFLINE=1 \
    GIT_SHA=$GIT_SHA \
    PORT=10000 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/app \
    TLDEXTRACT_CACHE=/home/app/.cache/python-tldextract

# Empty = no network fetch of the public suffix list at startup (faster cold start); tldextract
# uses the snapshot bundled with the package instead.
ENV TLDEXTRACT_PUBLIC_SUFFIX_LIST_URLS=""

USER app
EXPOSE 10000

# CMD, not ENTRYPOINT, so `docker run <image> id -u` runs `id` (CI check).
# `exec` makes uvicorn PID 1, so it receives SIGTERM directly. One worker: 512 MB is the budget.
# --no-proxy-headers: the app reads X-Forwarded-For itself, using TRUSTED_PROXY_COUNT.
CMD ["sh", "-c", "exec uvicorn supportops.main:app --host 0.0.0.0 --port \"$PORT\" --workers 1 --no-proxy-headers"]
