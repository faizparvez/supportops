---
name: feature-status
description: Shows where the current feature is in the spec-driven workflow (spec, review, design, tasks, build, validate, test, code review, learn, ship) and the exact next command. Cheap; reads file names and a few lines only.
disable-model-invocation: true
argument-hint: '[NN-slug] (defaults to the current branch''s feature)'
allowed-tools: Read Glob Grep Bash(git rev-parse *) Bash(git status *) Bash(bash .claude/sdd/review-hash.sh *)
---

Feature: $ARGUMENTS. If empty, take it from the branch name `feat/NN-slug` (`git rev-parse --abbrev-ref HEAD`). On `main` with no argument, list the folders in `docs/specs/` with each one's spec Status, then say "Next: /create-spec <feature>" and stop.

Check `docs/specs/<feature>/` using Glob and Grep only (never read whole files):

1. **Spec**: `spec.md` exists; its `Status:` line.
2. **Spec review**: `spec-review.md` exists (optional).
3. **Design**: `design.md` exists; its `Status:` line.
4. **Design review**: `design-review.md` exists (optional).
5. **Tasks**: `tasks.md` exists; count `- [x]` and `- [ ]`.
6. **Validate**: `validation.md`, its `Result:` line.
7. **Test**: `test-report.md`, its `Verdict:` line.
8. **Code review**: `review.md`, its `Verdict:` line, and whether `Reviewed-hash:` still equals `bash .claude/sdd/review-hash.sh`.
9. **Learn** (only if `.claude/skills/learn/SKILL.md` exists): a file in `docs/learning/features/` containing `branch: <current branch>`.
10. **Ship**: uncommitted changes (`git status --porcelain`).

Reply in at most 12 lines: a checklist with ✓ (done), ○ (not yet) or ! (needs attention: review stale, verdict CHANGES REQUESTED, failing validation), then **Next:** the single next command.

Order: `/create-spec` → review the spec → `/design` → review the design → `/tasks` → `/build` → `/validate` → `/test-feature` → `/code-review-feature` → `/learn` → `/ship-feature`.
