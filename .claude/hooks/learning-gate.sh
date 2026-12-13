#!/usr/bin/env bash
# Learning gate (Claude Code PreToolUse hook, runs in Git Bash on Windows).
# Blocks `git push` from a feature branch that changes application code
# when no note under <NOTES_DIR>/features/ names that branch ("branch: <name>").
# Exit 2 = block; stderr is shown to Claude. Any other problem = allow (never trap you).

# --- Only act on a real `git push` ---------------------------------------------------
# Claude Code's `if` filter can't parse complex commands (subshells, loops, $(...)),
# so it runs the hook for them just in case. Check the actual command ourselves.
# Claude Code sends the tool call as JSON on stdin; no jq needed.
if [ ! -t 0 ]; then
  input=$(cat)
  cmd=$(printf '%s' "$input" | tr -d '\n' \
        | grep -o '"command"[[:space:]]*:[[:space:]]*"\([^"\\]\|\\.\)*"' | head -n 1)
  if [ -n "$cmd" ]; then
    # git, then any global options (-C <dir>, -c <k=v>, --flag), then the push subcommand
    push_re='(^|[^[:alnum:]_./-])git([[:space:]]+(-C|-c)[[:space:]]+[^[:space:]]+|[[:space:]]+--?[[:alnum:]-]+(=[^[:space:]]+)?)*[[:space:]]+push([^[:alnum:]_-]|$)'
    printf '%s' "$cmd" | grep -Eq "$push_re" || exit 0
  fi
  # No command field found: fall through and check, so the gate never silently disappears.
fi

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd) || exit 0
root=$(cd "$here/../.." && pwd) || exit 0
cd "$root" || exit 0

# Defaults, then project settings (CRLF-safe).
CODE_DIRS="backend frontend eval"; BASE_BRANCH="main"
EXEMPT_BRANCHES="main master chore/* docs/*"; NOTES_DIR="docs/learning"; GATE_ENABLED="true"
conf="$root/.claude/learning.conf"
[ -f "$conf" ] && source <(tr -d '\r' < "$conf")
[ "$GATE_ENABLED" = "true" ] || exit 0

branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null) || exit 0
[ "$branch" = "HEAD" ] && exit 0
set -f   # treat branch patterns literally, no filename globbing
for p in $EXEMPT_BRANCHES; do
  case "$branch" in $p) exit 0 ;; esac
done
set +f

base="$BASE_BRANCH"
git rev-parse --verify -q "$base" >/dev/null 2>&1 || base="origin/$BASE_BRANCH"
git rev-parse --verify -q "$base" >/dev/null 2>&1 || exit 0

changed=$(git diff --name-only "$base"...HEAD 2>/dev/null)
[ -n "$changed" ] || exit 0

# Does the branch touch application code?
if [ -n "$CODE_DIRS" ]; then
  pattern="^($(echo "$CODE_DIRS" | tr -s ' ' '|'))/"
else
  pattern="^[^.]"   # no CODE_DIRS set: any non-hidden path outside the notes counts
fi
echo "$changed" | grep -v "^$NOTES_DIR/" | grep -Eq "$pattern" || exit 0

# Is there a feature note for this branch? Checked on disk, so it works whether
# the notes are committed or gitignored. /learn writes a "branch: <name>" line.
if [ -d "$NOTES_DIR/features" ] && grep -rqFx --include='*.md' "branch: $branch" "$NOTES_DIR/features" 2>/dev/null; then
  exit 0
fi

cat >&2 <<EOF
Push blocked by the learning gate: branch '$branch' changes application code
but no note in $NOTES_DIR/features/ has the line "branch: $branch".
Tell the user, and suggest they run /learn (it writes the note in a subagent), then push again.
(To skip for a non-feature branch, name it chore/... or docs/..., or edit .claude/learning.conf.)
EOF
exit 2
