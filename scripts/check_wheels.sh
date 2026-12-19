#!/usr/bin/env bash
# Check that every runtime dependency resolves to cp313 (or pure-Python) wheels on the three
# platforms this project must run on (CLAUDE.md, ADR-0001): Windows dev laptop, Render
# (linux/amd64) and the Oracle fallback (linux/arm64). --only-binary :all: forbids sdists, so
# a package that would need compiling on one of them fails here instead of at deploy time.
# Usage (from the repo root):  bash scripts/check_wheels.sh
set -uo pipefail

cd "$(dirname "$0")/.."

platforms=(x86_64-pc-windows-msvc x86_64-manylinux_2_28 aarch64-manylinux_2_28)
failed=0

for p in "${platforms[@]}"; do
  if out=$(uv pip compile pyproject.toml --quiet --python-version 3.13 \
      --python-platform "$p" --only-binary :all: 2>&1 > /dev/null); then
    echo "OK $p"
  else
    echo "FAIL $p"
    echo "$out"
    failed=1
  fi
done

exit "$failed"
