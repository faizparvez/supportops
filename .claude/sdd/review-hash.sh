#!/usr/bin/env bash
# Prints one fingerprint of the feature's code changes against the base branch
# (committed + uncommitted + new files), excluding docs/specs, docs/learning and kit temp files.
# Same result whether or not the changes are committed. /code-review-feature records it;
# /ship-feature compares it, so code changed after the review is detected.
# Usage: bash .claude/sdd/review-hash.sh [base-branch]
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
bash "$here/collect-diff.sh" --stdout "${1:-main}" | git hash-object --stdin
