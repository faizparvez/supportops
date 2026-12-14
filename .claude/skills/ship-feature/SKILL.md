---
name: ship-feature
description: Ships a reviewed feature. Checks the review gate, commits, pushes, opens a PR with GitHub CLI, waits for CI to pass, squash-merges, deletes the branch and returns to an up-to-date main. The last stage of the spec-driven workflow.
disable-model-invocation: true
argument-hint: '<NN-slug> [override]'
arguments: [feature, override]
allowed-tools: Read Glob Grep Bash(git *) Bash(gh *) Bash(bash .claude/sdd/review-hash.sh *)
---

Feature: **$feature**. Override: **$override**.

Running this skill is the author's explicit request to commit, push, open and merge a PR, delete the feature branch and switch to main.

## 1. Gate (stop at the first failure and say how to fix it)
1. `gh auth status` succeeds. If not: "Install and sign in to GitHub CLI: `winget install --id GitHub.cli -e`, then `gh auth login`."
2. The current branch is not `main`/`master`, and it matches `feat/$feature` (or confirm with the author if it's named differently). Store it as BRANCH.
3. `docs/specs/$feature/review.md` exists, and its `Verdict:` line is not `CHANGES REQUESTED`. If it is, stop unless $override is `override`; then record the override and the reason the author gives in review.md.
4. Freshness: `bash .claude/sdd/review-hash.sh` equals `Reviewed-hash:` in review.md. If not: "Code changed after the review. Run `/code-review-feature $feature recheck`." (Override as above.)
5. If `docs/specs/$feature/validation.md` or `test-report.md` is missing, or not passing, warn and ask whether to continue.
6. Learning kit installed (`.claude/skills/learn/SKILL.md` exists) and no file in `docs/learning/features/` contains the line `branch: <BRANCH>`: stop with "Run /learn first (the push gate will block otherwise)."

## 2. Commit
- `git status --porcelain`. Make sure no secrets are staged: never commit `.env` or files containing keys or passwords; stop and ask if you see one.
- If anything is uncommitted: `git add -A`, then commit with a Conventional Commit message: lowercase, under 72 characters, no period, saying what the user can now do. Example: `feat: customers can look up their own orders`.

## 3. Push and open the PR
- `git push -u origin <BRANCH>`
- `gh pr create --base main --head <BRANCH> --title "<plain-English feature title>" --body-file <tmp file>`. The body:
  - **What this PR does**: the spec overview, in one paragraph.
  - **Changes**: each changed file with one line.
  - **Acceptance criteria**: the spec's list, ticked using the validation evidence.
  - **Review**: the verdict, and any override with its reason.
  - **How to test**: steps from the spec and CLAUDE.md commands.
  - Links to `docs/specs/$feature/`.
- Note the PR number and URL.

## 4. Wait for CI
- Wait quietly (the watch output repeats and would fill the session): `gh pr checks <number> --watch --fail-fast --interval 30 > /dev/null 2>&1; echo "exit=$?"`, with a 10-minute command timeout. If it times out, run it again.
- Then run `gh pr checks <number>` once to see the result.
- No checks reported: wait 30 seconds and look once more. Still none: ask "No CI checks ran. Merge anyway?"
- A check failed: show only the failing check's name and log link, and stop. Don't merge. The author fixes it on the branch, then re-runs `/ship-feature $feature`.

## 5. Merge and clean up
```
git checkout main
gh pr merge <number> --squash --delete-branch
git pull --ff-only
git branch -D <BRANCH>        # only if it still exists locally
```
If the merge fails (conflicts, branch protection), stop and show the error; the PR stays open.

## 6. Summary
```
Shipped <feature>
✓ Committed   <message>
✓ PR          <url>
✓ CI          passed
✓ Merged      squash into main
✓ Cleaned up  remote and local branch deleted; on main, up to date
Next: update your mentor's progress log, then /create-spec for the next feature.
```
