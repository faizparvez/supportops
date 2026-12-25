#!/usr/bin/env bash
# Check the VM's Compose file in CI (spec 05, AC9; needs docker with Compose and jq).
#
# Renders deploy/compose.yaml with placeholder values and asserts its shape with jq, then runs
# the built image once through Compose to prove a `$` in a single-quoted secret reaches the
# container unchanged.
#
# Two renders: `config` inlines env_file into `environment` (and shows `$` as `$$`), so the
# resolved one checks limits, ports, volumes, logging and what Caddy receives, and the
# `--no-env-resolution` one checks that app reads its secrets through env_file.
#
# Usage: bash scripts/check_compose.sh <image>     e.g. supportops:ci (repository:tag)
# Exit: non-zero if any assertion fails; every assertion is logged.
set -euo pipefail

if [[ $# -ne 1 || $1 != *:* ]]; then
  echo "usage: bash scripts/check_compose.sh <repository:tag>" >&2
  exit 2
fi

cd "$(dirname "$0")/.."

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Placeholder secrets: single-quoted, as on the VM. `$` must survive (R13).
secrets="$work/app.env"
cat >"$secrets" <<'EOF'
APP_ENV='production'
APP_DATABASE_URL='postgresql+psycopg://supportops_app:placeholder@db.example.test/supportops'
JWT_SECRET='ab$cd'
IP_HASH_SECRET='placeholder-ip-hash-secret-0123456789'
TRUSTED_PROXY_COUNT='1'
SPIKE_ENABLED='false'
EOF

export IMAGE_REPO=${1%:*}
export APP_SHA=${1##*:}
export SITE_DOMAIN=example.test
export APP_ENV_FILE=$secrets

compose() { docker compose -f deploy/compose.yaml "$@"; }

compose config --format json >"$work/resolved.json"
compose config --no-env-resolution --format json >"$work/unresolved.json"

failed=0
# check <description> <jq expression> <file>: the expression must be true.
check() {
  if jq -e "$2" "$3" >/dev/null; then
    echo "ok:   $1"
  else
    echo "FAIL: $1"
    failed=1
  fi
}

resolved="$work/resolved.json"
unresolved="$work/unresolved.json"
two_gib='(tostring) as $v | ($v == "2147483648" or $v == "2g")'

check "exactly two services, app and caddy" \
  '.services | keys == ["app", "caddy"]' "$resolved"
check "app mem_limit is 2 GiB" ".services.app.mem_limit | $two_gib" "$resolved"
check "app memswap_limit is 2 GiB (no swap)" ".services.app.memswap_limit | $two_gib" "$resolved"
check "app restarts unless stopped" \
  '.services.app.restart == "unless-stopped"' "$resolved"
check "app publishes no ports" '.services.app | has("ports") | not' "$resolved"
check "app has no healthcheck" '.services.app | has("healthcheck") | not' "$resolved"
check "app image is IMAGE_REPO:APP_SHA, never latest" \
  ".services.app.image == \"$IMAGE_REPO:$APP_SHA\" and (.services.app.image | endswith(\":latest\") | not)" \
  "$resolved"
check "app reads its secrets through env_file" \
  "[.services.app.env_file[]?.path] == [\"$APP_ENV_FILE\"]" "$unresolved"
check "caddy has no env_file" '.services.caddy | has("env_file") | not' "$unresolved"
check "caddy environment is exactly SITE_DOMAIN" \
  '.services.caddy.environment | keys == ["SITE_DOMAIN"]' "$resolved"
check "caddy publishes exactly 80 and 443" \
  '[.services.caddy.ports[] | "\(.published):\(.target)"] | sort == ["443:443", "80:80"]' \
  "$resolved"
check "caddy keeps /data and /config in named volumes" \
  '[.services.caddy.volumes[] | select(.type == "volume") | .target] | sort
   == ["/config", "/data"]' "$resolved"
check "both services log to json-file, 10m x 3" \
  '[.services[] | .logging | .driver == "json-file" and .options["max-size"] == "10m"
    and .options["max-file"] == "3"] | all' "$resolved"

# The container's real environment, so this doesn't depend on how `config` escapes `$`.
actual=$(compose run --rm --no-deps -T app printenv JWT_SECRET)
if [ "$actual" = 'ab$cd' ]; then
  echo "ok:   JWT_SECRET='ab\$cd' reaches the container unchanged"
else
  echo "FAIL: JWT_SECRET='ab\$cd' was changed on the way into the container"
  failed=1
fi

compose down --remove-orphans >/dev/null 2>&1 || true

if [ "$failed" != 0 ]; then
  echo "check_compose: some assertions failed" >&2
  exit 1
fi
echo "check_compose: every assertion passed"
