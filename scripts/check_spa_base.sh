#!/usr/bin/env bash
# Fail if the built SPA would load anything from outside /app/ (spec 05, R3).
# The API serves the SPA only under /app, so a src or href without that prefix would 404 in
# production while working fine on the Vite dev server.
# Usage (from the repo root, after `npm run build`):  bash scripts/check_spa_base.sh frontend/dist
set -euo pipefail

dist="${1:?usage: check_spa_base.sh <dist dir>}"
index="$dist/index.html"

if [ ! -f "$index" ]; then
  echo "check_spa_base: $index not found; run the frontend build first" >&2
  exit 1
fi

# Every src="..." and href="..." value in the built index.
urls=$(grep -oE '(src|href)="[^"]*"' "$index" | sed -E 's/^(src|href)="(.*)"$/\2/' || true)

if [ -z "$urls" ]; then
  echo "check_spa_base: no src or href found in $index" >&2
  exit 1
fi

bad=$(printf '%s\n' "$urls" | grep -v '^/app/' || true)
if [ -n "$bad" ]; then
  echo "check_spa_base: these URLs in $index don't start with /app/:" >&2
  printf '  %s\n' "$bad" >&2
  exit 1
fi

echo "check_spa_base: every src and href in $index starts with /app/"
