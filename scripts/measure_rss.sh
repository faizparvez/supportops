#!/usr/bin/env bash
# Print one Markdown table row of the spike's memory readings from a running server.
#
# Works against the local server, the CI container and Render alike, because it only uses HTTP:
# Render free has no shell, so the numbers must come from the served process's /spike report.
# Fields are read with grep, not jq (jq isn't in Git Bash) and not Python (no venv needed).
#
# Usage: bash scripts/measure_rss.sh <base-url> [label] [--header]
#   MEMORY_LIMIT_MIB  container memory limit in MiB (default: 512, Render free)
#   THRESHOLD_PCT     verdict threshold as a percentage of the limit (default: 90 -> 460.8 MiB)
#
# The verdict compares peak RSS (rss_peak_mib, VmHWM) with the threshold: an OOM kill happens at
# the peak, so it is the cautious reading (design Q1). A null value (Windows has no /proc) prints
# n/a, and the verdict is N/A if peak RSS is null (design Q3).
# Exit: 0 when a row is printed (PASS or FAIL alike), 1 on a timeout or a disabled spike.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: bash scripts/measure_rss.sh <base-url> [label] [--header]" >&2
  exit 2
fi

BASE_URL="${1%/}"
LABEL="${2:-$BASE_URL}"
HEADER="${3:-}"
if [[ "$LABEL" == "--header" ]]; then # allow `<url> --header` without a label
  LABEL="$BASE_URL"
  HEADER="--header"
fi

MEMORY_LIMIT_MIB="${MEMORY_LIMIT_MIB:-512}"
THRESHOLD_PCT="${THRESHOLD_PCT:-90}"
WAIT_SECONDS=300

# Wait for /health: a sleeping Render instance can take a while to wake up.
deadline=$((SECONDS + WAIT_SECONDS))
until [[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 30 "$BASE_URL/health" || true)" == "200" ]]; do
  if ((SECONDS >= deadline)); then
    echo "timeout: $BASE_URL/health not 200 after ${WAIT_SECONDS}s" >&2
    exit 1
  fi
  sleep 2
done

body_file="$(mktemp)"
trap 'rm -f "$body_file"' EXIT
code="$(curl -s -o "$body_file" -w '%{http_code}' --max-time 30 "$BASE_URL/spike" || true)"
if [[ "$code" == "404" ]]; then
  echo "spike disabled at $BASE_URL" >&2
  exit 1
fi
if [[ "$code" != "200" ]]; then
  echo "unexpected HTTP $code from $BASE_URL/spike" >&2
  exit 1
fi
body="$(cat "$body_file")"

# field <name>: the raw JSON value of a top-level scalar field ("null", "true", "412.3", ...).
field() {
  local match
  match="$(grep -o "\"$1\":[^,}]*" <<<"$body" | head -n 1 || true)"
  if [[ -z "$match" ]]; then
    echo "null"
  else
    echo "${match#*:}"
  fi
}

# show <value>: n/a for null, the value itself otherwise.
show() {
  if [[ "$1" == "null" ]]; then echo "n/a"; else echo "$1"; fi
}

# pct <value>: the value as a percentage of the limit, one decimal, or n/a.
pct() {
  if [[ "$1" == "null" ]]; then
    echo "n/a"
  else
    awk -v v="$1" -v lim="$MEMORY_LIMIT_MIB" 'BEGIN { printf "%.1f%%", v * 100 / lim }'
  fi
}

reranker="$(field reranker_enabled)"
after_imports="$(field rss_after_imports_mib)"
after_models="$(field rss_after_models_mib)"
steady="$(field rss_steady_mib)"
peak="$(field rss_peak_mib)"
cgroup_peak="$(field cgroup_peak_mib)"

if [[ "$peak" == "null" ]]; then
  verdict="N/A"
else
  verdict="$(awk -v p="$peak" -v lim="$MEMORY_LIMIT_MIB" -v pct="$THRESHOLD_PCT" \
    'BEGIN { if (p <= lim * pct / 100) print "PASS"; else print "FAIL" }')"
fi

if [[ "$HEADER" == "--header" ]]; then
  echo "| label | reranker | after_imports | after_models | steady | peak | cgroup_peak | steady_% | peak_% | verdict |"
  echo "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"
fi

echo "| $LABEL | $(show "$reranker") | $(show "$after_imports") | $(show "$after_models") | $(show "$steady") | $(show "$peak") | $(show "$cgroup_peak") | $(pct "$steady") | $(pct "$peak") | $verdict |"
