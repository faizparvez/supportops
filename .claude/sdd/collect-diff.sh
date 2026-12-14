#!/usr/bin/env bash
# The feature's full change set (committed + uncommitted + new files) against the base branch,
# excluding docs/specs, docs/learning and kit temp files. Uses a throwaway git index, so your
# real staging area is never touched and the output is the same whether or not you committed.
#   bash .claude/sdd/collect-diff.sh <feature-folder> [base]   -> writes .claude/sdd/tmp/<feature-folder>.diff
#   bash .claude/sdd/collect-diff.sh --stdout [base]           -> prints the diff
set -u
if [ "${1:-}" = "--stdout" ]; then out=""; base="${2:-main}"
else name="${1:?feature folder name required, e.g. 03-order-lookup}"; base="${2:-main}"; out=".claude/sdd/tmp/$name.diff"; fi
git rev-parse --verify -q "$base" >/dev/null 2>&1 || base="origin/$base"

excl=(':(exclude)docs/specs' ':(exclude)docs/learning' ':(exclude).claude/sdd/tmp')
idx=$(mktemp); trap 'rm -f "$idx"' EXIT
cp "$(git rev-parse --git-path index)" "$idx" 2>/dev/null || GIT_INDEX_FILE="$idx" git read-tree HEAD
GIT_INDEX_FILE="$idx" git add -A -- . "${excl[@]}" 2>/dev/null
diff_cmd() { GIT_INDEX_FILE="$idx" git diff --cached --no-color "$base" -- . "${excl[@]}"; }

if [ -z "$out" ]; then diff_cmd; exit 0; fi
mkdir -p .claude/sdd/tmp
diff_cmd > "$out"
files=$(grep -c '^diff --git' "$out" || true)
lines=$(wc -l < "$out" | tr -d ' ')
echo "$out  ($files files, $lines lines)"
