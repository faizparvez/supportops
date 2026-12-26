#!/usr/bin/env bash
# Deploy one commit's image on the VM, or roll back to one (spec 05, ADR-0025).
#
# Usage:  bash deploy.sh <40-hex-sha>      (by hand on the VM, as the deploy user)
#         ssh <key> <user>@<host> <sha>    (CI; forced command, SHA read from SSH_ORIGINAL_COMMAND)
#
# Input:  the SHA is $SSH_ORIGINAL_COMMAND when set, else $1, and must match ^[0-9a-f]{40}$
#         exactly. It is only ever compared and passed as an argument, never evaluated or echoed.
#
# Env (defaults; sshd passes no user environment, so CI can't override them):
#   DEPLOY_DIR               the directory of this script
#   APP_ENV_FILE             /etc/supportops/app.env (exported, so Compose reads the same file)
#   HEALTH_TIMEOUT_SECONDS   90
#   HEALTH_INTERVAL_SECONDS  3
#
# Exit codes:
#   0  deployed and healthy ("deployed <sha>")
#   2  bad or missing SHA
#   3  .env or secrets file refused (prints key names only, never values)
#   4  pull failed; nothing touched
#   5  new SHA unhealthy or wrong image; rolled back, previous SHA healthy
#   6  new SHA unhealthy and no previous SHA, or the rollback is unhealthy too; app left in place
#   7  another deploy holds the lock
#   8  app healthy and recorded, but `docker compose up -d caddy` failed
set -euo pipefail

# Byte-wise character ranges: in some locales [a-f] also matches upper-case letters.
export LC_ALL=C

readonly SHA_PATTERN='^[0-9a-f]{40}$'
readonly IMAGE_REPO_PATTERN='^ghcr\.io/[a-z0-9._-]+/supportops$'
readonly KEY_NAME_PATTERN='^[A-Z_][A-Z0-9_]*$'
readonly SINGLE_QUOTED='^'"'"'([^'"'"']*)'"'"
readonly DOUBLE_QUOTED='^"([^"]*)"'

DEPLOY_DIR=${DEPLOY_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}
APP_ENV_FILE=${APP_ENV_FILE:-/etc/supportops/app.env}
export APP_ENV_FILE
HEALTH_TIMEOUT_SECONDS=${HEALTH_TIMEOUT_SECONDS:-90}
HEALTH_INTERVAL_SECONDS=${HEALTH_INTERVAL_SECONDS:-3}

SHA=""
IMAGE_REPO=""
LOCK_HELD=0

say() { printf 'deploy: %s\n' "$*"; }

fail() {
  local code=$1
  shift
  printf 'deploy: %s\n' "$*" >&2
  exit "$code"
}

# The SHA to deploy. Anything else, including no command at all, stops here (R17).
read_sha() {
  local input
  if [ -n "${SSH_ORIGINAL_COMMAND+set}" ]; then
    input=$SSH_ORIGINAL_COMMAND
  else
    input=${1-}
  fi
  if [[ ! $input =~ $SHA_PATTERN ]]; then
    fail 2 "refused: expected a 40-character lowercase hex SHA"
  fi
  SHA=$input
}

# Only the lock this run created is removed, never another deploy's.
release_lock() {
  if [ "$LOCK_HELD" = 1 ]; then
    rmdir deploy.lock 2>/dev/null || true
  fi
}

take_lock() {
  if ! mkdir deploy.lock 2>/dev/null; then
    fail 7 "another deploy holds $DEPLOY_DIR/deploy.lock"
  fi
  LOCK_HELD=1
}

# trim VAR TEXT: VAR = TEXT without leading and trailing whitespace (no subshell: it runs for
# every line of every env file).
trim() {
  local text=$2
  text="${text#"${text%%[![:space:]]*}"}"
  text="${text%"${text##*[![:space:]]}"}"
  printf -v "$1" '%s' "$text"
}

# Reads an env file the way Compose does (keys and quoting) into PARSED: KEY (upper-cased,
# as pydantic-settings matches names) -> value. The last occurrence of a key wins.
declare -A PARSED
parse_env_file() {
  local file=$1 line key value
  PARSED=()
  while IFS= read -r line || [ -n "$line" ]; do
    trim line "${line%$'\r'}"
    if [ -z "$line" ] || [[ $line == \#* ]]; then
      continue
    fi
    if [[ $line == export[[:space:]]* ]]; then
      trim line "${line#export}"
    fi
    if [[ $line == *=* ]]; then
      trim key "${line%%=*}"
      trim value "${line#*=}"
    else
      key=$line
      value=""
    fi
    if [[ $value =~ $SINGLE_QUOTED ]] || [[ $value =~ $DOUBLE_QUOTED ]]; then
      value=${BASH_REMATCH[1]}
    else
      trim value "${value%%[[:space:]]#*}"
    fi
    PARSED[${key^^}]=$value
  done <"$file"
}

# A key name is printed only if it looks like one: a line pasted without `=` could be a secret.
key_label() {
  if [[ $1 =~ $KEY_NAME_PATTERN ]]; then printf '%s' "$1"; else printf 'a line that is not KEY=value'; fi
}

# The project's .env holds the three non-secret values only (R13), so a secret pasted into the
# wrong file stops the deploy instead of being interpolated into compose.yaml.
check_compose_env() {
  local key problems=()
  if [ ! -r .env ]; then
    fail 3 ".env refused: $DEPLOY_DIR/.env not readable"
  fi
  parse_env_file .env
  for key in "${!PARSED[@]}"; do
    case "$key" in
      SITE_DOMAIN | IMAGE_REPO | APP_SHA) ;;
      *) problems+=("unexpected $(key_label "$key")") ;;
    esac
  done
  # Compose interpolates ${SITE_DOMAIN:?} for every call, `up -d app` and `exec` included, so
  # without it every docker step fails and the run would end in a misleading exit 6.
  if [ -z "${PARSED[SITE_DOMAIN]-}" ]; then
    problems+=("missing SITE_DOMAIN")
  fi
  IMAGE_REPO=${PARSED[IMAGE_REPO]-}
  if [[ ! $IMAGE_REPO =~ $IMAGE_REPO_PATTERN ]]; then
    problems+=("IMAGE_REPO must be ghcr.io/<owner>/supportops")
  fi
  if [ "${#problems[@]}" -gt 0 ]; then
    fail 3 ".env refused: $(join_problems "${problems[@]}")"
  fi
}

# The running API gets the app role only; the owner URL, test URLs and the seed password never
# reach the VM's container (R14). A value still holding the example's REPLACE_ME is refused
# too: a forgotten chat key would pass /health (which never calls the LLM) and break every chat.
# Checked before any docker call.
check_secrets_file() {
  local key problems=()
  if [ ! -r "$APP_ENV_FILE" ]; then
    fail 3 "app.env refused: $APP_ENV_FILE not readable"
  fi
  parse_env_file "$APP_ENV_FILE"
  for key in "${!PARSED[@]}"; do
    if [ "$key" = DATABASE_URL ] || [ "$key" = SEED_ADMIN_PASSWORD ] ||
      [[ $key =~ ^TEST_.*DATABASE_URL$ ]]; then
      problems+=("forbidden $key")
    fi
    if [[ ${PARSED[$key]} == *REPLACE_ME* ]]; then
      problems+=("placeholder left in $(key_label "$key")")
    fi
  done
  for key in APP_DATABASE_URL CHECKPOINT_DATABASE_URL JWT_SECRET IP_HASH_SECRET; do
    if [ -z "${PARSED[$key]-}" ]; then
      problems+=("missing $key")
    fi
  done
  if [ "${PARSED[TRUSTED_PROXY_COUNT]-}" != 1 ]; then
    problems+=("missing TRUSTED_PROXY_COUNT=1")
  fi
  local spike=${PARSED[SPIKE_ENABLED]-}
  if [ "${spike,,}" != false ]; then
    problems+=("missing SPIKE_ENABLED=false")
  fi
  if [ "${#problems[@]}" -gt 0 ]; then
    fail 3 "app.env refused: $(join_problems "${problems[@]}")"
  fi
}

join_problems() {
  local IFS=';'
  printf '%s' "$*" | sed 's/;/; /g'
}

# One line per state file, written to a temp file and renamed, so a crash never leaves half a SHA.
write_state() {
  mkdir -p state
  printf '%s\n' "$2" >"state/$1.tmp"
  mv "state/$1.tmp" "state/$1"
}

# The SHA in state/<name>, or nothing. A file that doesn't hold a valid SHA is ignored.
read_state() {
  local value=""
  if [ -f "state/$1" ]; then
    IFS= read -r value <"state/$1" || true
  fi
  if [[ $value =~ $SHA_PATTERN ]]; then printf '%s' "$value"; fi
}

# Points Compose at one SHA: rewrites APP_SHA in the project's .env, keeping every other line.
set_app_sha() {
  local sha=$1 line written=0
  {
    while IFS= read -r line || [ -n "$line" ]; do
      if [[ $line =~ ^[[:space:]]*(export[[:space:]]+)?APP_SHA= ]]; then
        if [ "$written" = 0 ]; then
          printf 'APP_SHA=%s\n' "$sha"
          written=1
        fi
      else
        printf '%s\n' "$line"
      fi
    done <.env
    if [ "$written" = 0 ]; then printf 'APP_SHA=%s\n' "$sha"; fi
  } >.env.tmp
  mv .env.tmp .env
}

pull_image() {
  if ! docker pull "$IMAGE_REPO:$SHA"; then
    fail 4 "pull failed, nothing changed"
  fi
}

# A failed `up` is not fatal here: the health wait that follows fails, and that decides.
start_app() {
  if ! docker compose up -d app; then
    say "docker compose up -d app failed"
  fi
}

# Inside the container: the image has no curl, and the public URL would also test DNS, TLS and
# Caddy, which must not decide a rollback. The 6 s timeout sits above /health's own 4 s bound.
readonly HEALTH_PROBE='import json,urllib.request as u
r=u.urlopen("http://127.0.0.1:10000/health",timeout=6); b=json.load(r); print(json.dumps(b))
raise SystemExit(0 if r.status==200 and b.get("status")=="ok" and b.get("db")=="ok" else 1)'

# True once /health answers 200 with "db":"ok"; false after HEALTH_TIMEOUT_SECONDS. A cold Neon
# answers "db":"error" for a while, which is why this retries.
wait_healthy() {
  local deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
  while :; do
    if docker compose exec -T app python -c "$HEALTH_PROBE"; then
      return 0
    fi
    if [ "$SECONDS" -ge "$deadline" ]; then
      return 1
    fi
    sleep "$HEALTH_INTERVAL_SECONDS"
  done
}

# True when the running app container was created from $IMAGE_REPO:<sha>.
running_image_is() {
  local id image
  id=$(docker compose ps -q app) || return 1
  if [ -z "$id" ]; then
    say "no running app container"
    return 1
  fi
  image=$(docker inspect -f '{{.Config.Image}}' "$id") || return 1
  if [ "$image" != "$IMAGE_REPO:$1" ]; then
    say "running image is $image, expected $IMAGE_REPO:$1"
    return 1
  fi
}

# Frees disk: removes this repository's SHA tags other than current and previous (R20). Never
# fails a deploy.
prune_images() {
  local ref tag previous
  previous=$(read_state previous)
  while IFS= read -r ref; do
    case "$ref" in
      "$IMAGE_REPO":*) tag=${ref#"$IMAGE_REPO":} ;;
      *) continue ;;
    esac
    if [[ ! $tag =~ $SHA_PATTERN ]] || [ "$tag" = "$SHA" ] || [ "$tag" = "$previous" ]; then
      continue
    fi
    docker image rm "$ref" || true
  done < <(docker image ls --format '{{.Repository}}:{{.Tag}}' "$IMAGE_REPO" || true)
}

main() {
  read_sha "$@"
  # The forced command starts in the deploy user's home; Compose finds compose.yaml and .env
  # in the working directory.
  cd "$DEPLOY_DIR"
  trap release_lock EXIT
  take_lock
  check_compose_env
  check_secrets_file
  say "deploying $SHA"

  pull_image
  local prev rollback_to
  prev=$(read_state current)
  # Rolling back to the SHA that just failed would only repeat the failure.
  rollback_to=$prev
  if [ "$prev" = "$SHA" ]; then rollback_to=""; fi

  set_app_sha "$SHA"
  start_app
  if ! wait_healthy || ! running_image_is "$SHA"; then
    if [ -z "$rollback_to" ]; then
      fail 6 "$SHA unhealthy and no previous SHA; app left for docker compose logs app"
    fi
    say "$SHA unhealthy or wrong image; rolling back to $rollback_to"
    set_app_sha "$rollback_to"
    start_app
    # The image check too: if this `up` failed, the new container is still running and may well
    # be healthy, and health alone would report a rollback that never happened.
    if wait_healthy && running_image_is "$rollback_to"; then
      fail 5 "rolled back to $rollback_to"
    fi
    fail 6 "rollback to $rollback_to also unhealthy or not running"
  fi

  # A redeploy of the current SHA keeps the older previous, so a rollback target remains.
  if [ -n "$prev" ] && [ "$prev" != "$SHA" ]; then
    write_state previous "$prev"
  fi
  write_state current "$SHA"

  if ! docker compose up -d caddy; then
    fail 8 "app healthy and recorded as $SHA, but docker compose up -d caddy failed"
  fi
  prune_images
  say "deployed $SHA"
}

main "$@"
