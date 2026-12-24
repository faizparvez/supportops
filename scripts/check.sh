#!/usr/bin/env bash
# Run the same checks as CI, locally. Usage (from the repo root):  bash scripts/check.sh
# Integration tests run only if TEST_DATABASE_URL is set in the environment or .env.
set -euo pipefail

cd "$(dirname "$0")/.."

# venv/Scripts on Windows, venv/bin on Linux/macOS.
if [ -x venv/Scripts/python.exe ]; then PY=venv/Scripts/python; else PY=venv/bin/python; fi

echo "== backend: ruff lint";   "$PY" -m ruff check .
echo "== backend: ruff format"; "$PY" -m ruff format --check .
echo "== backend: mypy";        "$PY" -m mypy
echo "== backend: pytest";      "$PY" -m pytest
echo "== backend: wheels";      bash scripts/check_wheels.sh

cd frontend
echo "== frontend: eslint";     npm run -s lint
echo "== frontend: tsc";        npm run -s typecheck
echo "== frontend: vitest";     npm run -s test
echo "== frontend: build";      npm run -s build
cd ..
echo "== frontend: SPA base";   bash scripts/check_spa_base.sh frontend/dist

echo "All checks passed."
