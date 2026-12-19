#!/usr/bin/env bash
# Time how long a (sleeping or just-started) server takes to answer /health.
#
# On Render free, an idle service spins down after about 15 minutes; the first request then waits
# for the container to start. Run this after 16+ idle minutes to time one cold start.
#
# Usage: bash scripts/measure_cold_start.sh <base-url>
# Prints: cold_start_seconds=<n> utc=<time>
# Exit: 0 on success, 1 if /health is not 200 with "status":"ok" within 300 s.
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "usage: bash scripts/measure_cold_start.sh <base-url>" >&2
  exit 2
fi

BASE_URL="${1%/}"
WAIT_SECONDS=300

start="$(date +%s.%N)"
deadline=$((SECONDS + WAIT_SECONDS))

while true; do
  # --max-time 120: the first request to a sleeping Render service is held until it wakes.
  body="$(curl -s --max-time 120 -w '\n%{http_code}' "$BASE_URL/health" || true)"
  code="${body##*$'\n'}"
  if [[ "$code" == "200" && "$body" == *'"status":"ok"'* ]]; then
    break
  fi
  if ((SECONDS >= deadline)); then
    echo "timeout: $BASE_URL/health not ok after ${WAIT_SECONDS}s" >&2
    exit 1
  fi
  sleep 1
done

end="$(date +%s.%N)"
elapsed="$(awk -v s="$start" -v e="$end" 'BEGIN { printf "%.1f", e - s }')"
echo "cold_start_seconds=$elapsed utc=$(date -u +%FT%TZ)"
