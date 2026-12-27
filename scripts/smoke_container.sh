#!/usr/bin/env bash
# Smoke-test the API image under a hard memory cap (CI only; needs docker, curl and jq).
#
# Starts the container with the spike on, waits for /health with "db":"ok", checks every /spike
# step status and memory field with jq, appends one row to the job summary, then stops the
# container and checks whether the kernel OOM-killed it.
#
# --memory-swap equal to --memory means no swap: without it Docker allows as much swap again as
# the memory limit, which would hide an OOM.
#
# Two modes (spec R15/R16, amended 2026-12-17):
#   gating (default)  any failed check or OOM kill exits 1 and fails the job
#   REPORT_ONLY=1     the outcome is written to the summary (an OOM kill shows as "OOM-killed"
#                     in the verdict cell) and the script exits 0. Used for the 512m runs, which
#                     record the old Render free limit (ADR-0023) and gate nothing.
#
# Usage: bash scripts/smoke_container.sh <image> <true|false>
#   $2            RERANKER_ENABLED for this run
#   MEMORY_LIMIT  docker --memory value (default: 512m)
#   ONNX_THREADS  onnxruntime threads (default: 1, the value the M0b gate was set with)
#   REPORT_ONLY   1 for report-only mode (default: 0)
#   APP_DATABASE_URL  app-role DSN of the CI Postgres service (required; via --network host)
#   CHECKPOINT_DATABASE_URL  same role for the graph runner's pool (optional; blank = no runner)
# APP_ENV=development is passed explicitly: the image defaults to production, which would refuse
# to start without JWT_SECRET and IP_HASH_SECRET.
# Exit: gating mode non-zero on any failed check; report-only mode 0 once a row is written.
set -euo pipefail

if [[ $# -ne 2 || ( "$2" != "true" && "$2" != "false" ) ]]; then
  echo "usage: bash scripts/smoke_container.sh <image> <true|false>" >&2
  exit 2
fi

IMAGE="$1"
RERANKER="$2"
MEMORY_LIMIT="${MEMORY_LIMIT:-512m}"
ONNX_THREADS="${ONNX_THREADS:-1}"
REPORT_ONLY="${REPORT_ONLY:-0}"
: "${APP_DATABASE_URL:?APP_DATABASE_URL must be set (the CI Postgres service)}"
PORT=8080
BASE_URL="http://localhost:$PORT"
WAIT_SECONDS=180
NAME="supportops-smoke-$MEMORY_LIMIT-reranker-$RERANKER"
LABEL="ci $MEMORY_LIMIT (onnx_threads=$ONNX_THREADS)"
if [[ "$REPORT_ONLY" == "1" ]]; then
  LABEL="$LABEL, report only"
fi

ok=0
row_written=0
# On any exit: print the logs if a check failed, then remove the container.
cleanup() {
  if [[ "$ok" != "1" ]]; then
    echo "---- container logs ($NAME) ----"
    docker logs "$NAME" 2>&1 || true
  fi
  docker rm -f "$NAME" > /dev/null 2>&1 || true
}
trap cleanup EXIT

# summary_row <row>: append a row to the job summary, with the table header if it's the first.
summary_row() {
  row_written=1
  echo "$1"
  [[ -n "${GITHUB_STEP_SUMMARY:-}" ]] || return 0
  if ! grep -q '^| label | reranker' "$GITHUB_STEP_SUMMARY" 2> /dev/null; then
    echo "| label | reranker | after_imports | after_models | steady | peak | cgroup_peak | steady_% | peak_% | verdict |" >> "$GITHUB_STEP_SUMMARY"
    echo "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |" >> "$GITHUB_STEP_SUMMARY"
  fi
  echo "$1" >> "$GITHUB_STEP_SUMMARY"
}

# fail <reason>: gating mode exits 1. Report-only mode records the reason in the summary (if no
# row was written yet) and exits 0, so the job goes on.
fail() {
  echo "FAIL: $*" >&2
  if [[ "$REPORT_ONLY" == "1" ]]; then
    if [[ "$row_written" == "0" ]]; then
      summary_row "| $LABEL | $RERANKER | - | - | - | - | - | - | - | $* |"
    fi
    echo "== report only: not failing the job"
    exit 0
  fi
  exit 1
}

echo "== smoke: $IMAGE, RERANKER_ENABLED=$RERANKER, ONNX_THREADS=$ONNX_THREADS, memory=$MEMORY_LIMIT, report_only=$REPORT_ONLY"
docker run -d --name "$NAME" --network host \
  --memory "$MEMORY_LIMIT" --memory-swap "$MEMORY_LIMIT" \
  -e PORT="$PORT" \
  -e APP_ENV=development \
  -e SPIKE_ENABLED=true \
  -e RERANKER_ENABLED="$RERANKER" \
  -e ONNX_THREADS="$ONNX_THREADS" \
  -e HF_HUB_OFFLINE=1 \
  -e APP_DATABASE_URL="$APP_DATABASE_URL" \
  -e CHECKPOINT_DATABASE_URL="${CHECKPOINT_DATABASE_URL:-}" \
  "$IMAGE" > /dev/null

# Wait for /health 200 with "db":"ok". Fail early if the container stops (OOM kill or crash).
deadline=$((SECONDS + WAIT_SECONDS))
while true; do
  if [[ "$(docker inspect -f '{{.State.Running}}' "$NAME")" != "true" ]]; then
    oom="$(docker inspect -f '{{.State.OOMKilled}}' "$NAME")"
    echo "OOMKilled=$oom"
    # No /spike report exists, so the row records how it ended; the "Spike step" log lines
    # (printed with the container logs) show how far it got.
    if [[ "$oom" == "true" ]]; then
      fail "OOM-killed before /health"
    fi
    fail "exited before /health"
  fi
  health="$(curl -s --max-time 5 "$BASE_URL/health" || true)"
  if [[ "$health" == *'"db":"ok"'* ]]; then
    break
  fi
  if ((SECONDS >= deadline)); then
    fail "/health not ok with db ok after ${WAIT_SECONDS}s"
  fi
  sleep 2
done
echo "health: $health"

spike="$(curl -sf --max-time 10 "$BASE_URL/spike")" || fail "GET /spike did not return 200"

# jq -e exits non-zero when the expression is false or null.
check() {
  local description="$1" expression="$2"
  if jq -e --arg reranker "$RERANKER" "$expression" <<<"$spike" > /dev/null; then
    echo "ok: $description"
  else
    fail "$description"
  fi
}

expected_rerank='if $reranker == "true" then "ok" else "skipped" end'

check "every init and workload status is ok or skipped" \
  '[.init[], .steps[]] | all(.status == "ok" or .status == "skipped")'
check "steps not tied to the reranker are ok (db included)" \
  '[.init.imports, .init.graph, .init.presidio, .init.embedder, .init.llm_clients,
    .steps.embed, .steps.presidio_analyze, .steps.db] | all(.status == "ok")'
check "reranker init and rerank step match RERANKER_ENABLED=$RERANKER" \
  "(.init.reranker.status == ($expected_rerank)) and (.steps.rerank.status == ($expected_rerank))"
check "reranker_enabled matches the flag" \
  '.reranker_enabled == ($reranker == "true")'
check "every ok workload step has a numeric duration_ms" \
  '[.steps[] | select(.status == "ok") | .duration_ms | type == "number"] | all'
check "rss_* and app_init_seconds are numbers" \
  '[.rss_after_imports_mib, .rss_after_models_mib, .rss_steady_mib, .rss_peak_mib,
    .app_init_seconds] | all(type == "number")'
check "cgroup_* are numbers or null" \
  '[.cgroup_current_mib, .cgroup_peak_mib, .cgroup_limit_mib]
    | all(type == "number" or type == "null")'
echo "app_init_seconds=$(jq -r '.app_init_seconds' <<<"$spike")"

# The row's percentages and verdict are against 512 MiB (measure_rss.sh defaults: the Render
# free limit ADR-0023 measured), even for a run with a larger cap, so rows stay comparable.
threads="$(jq -r '.onnx_threads' <<<"$spike")"
# Every command from here goes through `fail` or `|| true`: under `set -e` a bare failure would
# exit non-zero with no row, which a report-only run must never do (R16).
row="$(bash scripts/measure_rss.sh "$BASE_URL" "${LABEL/onnx_threads=$ONNX_THREADS/onnx_threads=$threads}")" \
  || fail "measure_rss.sh failed"

# Stop first, then write the row: an OOM kill is only known once the container has stopped.
docker stop "$NAME" > /dev/null || true
oom="$(docker inspect -f '{{.State.OOMKilled}}' "$NAME")" || oom="unknown"
echo "OOMKilled=$oom"
if [[ "$oom" == "true" ]]; then
  summary_row "${row% |} (OOM-killed) |"
  fail "OOM-killed after /spike"
fi
summary_row "$row"

ok=1
echo "== smoke passed (RERANKER_ENABLED=$RERANKER, memory=$MEMORY_LIMIT)"
