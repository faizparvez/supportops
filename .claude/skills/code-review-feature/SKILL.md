---
name: code-review-feature
description: Self code review gate for a feature. Runs code-reviewer (spec and correctness), security-reviewer and quality-reviewer in parallel; each writes its own report file. Records the overall verdict in review.md. Critical or high findings block /ship-feature.
disable-model-invocation: true
argument-hint: '<NN-slug> [recheck]'
arguments: [feature, mode]
allowed-tools: Read Glob Grep Write Edit Bash(bash .claude/sdd/collect-diff.sh *) Bash(bash .claude/sdd/review-hash.sh *)
---

Feature: **$feature**. Mode: **$mode** (empty = full review, `recheck` = verify fixes).

Keep this session small: never read the review files in full. Use the subagents' short replies and Grep.

## 1. Pre-flight
- `docs/specs/$feature/spec.md` must exist, or stop: "Spec not found."
- Run `bash .claude/sdd/collect-diff.sh $feature`. If it reports 0 files, stop: "No changes against main."

## 2. Review (mode empty)
Launch all three **in parallel, in one message**, with this task (fill in the reviewer's file name):
"Review feature `$feature`. Change set: `.claude/sdd/tmp/$feature.diff`. Feature folder: `docs/specs/$feature/`. Read CLAUDE.md and the ADRs the design cites. Review only the changed code. Write your report to `docs/specs/$feature/review-<code|security|quality>.md`."
- **code-reviewer** → `review-code.md`, **security-reviewer** → `review-security.md`, **quality-reviewer** → `review-quality.md`.
If any of them fails, say so and stop; don't present a partial review.

## 3. Record the verdict in `docs/specs/$feature/review.md`
- Overall verdict: CHANGES REQUESTED if any reviewer reported a critical or high finding; APPROVED WITH SUGGESTIONS if only medium or low; else APPROVED.
- Get the blocking lines without reading whole files: `Grep "critical|high"` in the three review files (rows of the findings tables only).
- Write:
```
Verdict: <overall>
Reviewed-hash: <output of bash .claude/sdd/review-hash.sh>
Date: YYYY-MM-DD

## Must fix (critical and high)
- [ ] <ID> <severity> <file:line> <one-line issue>

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)
```

## 4. Report and ask
At most 6 lines in chat: the verdict, counts, the must-fix lines. Then ask: "Which should I fix? (all blocking / all / IDs / none)". The author can read the reports in the editor. **Change no code until the author answers.**

## 5. After fixing (or mode `recheck`)
- Fix only the approved IDs (read just those findings with Grep by ID), then run the checks from CLAUDE.md.
- Re-run `bash .claude/sdd/collect-diff.sh $feature`, then use **code-reviewer** alone: "Recheck feature `$feature`: are findings <IDs> fixed in `.claude/sdd/tmp/$feature.diff`, with no new critical or high issues? Append a 'Recheck <date>' section to `docs/specs/$feature/review-code.md`."
- In review.md: tick fixed items, update the verdict, replace `Reviewed-hash` with a fresh `bash .claude/sdd/review-hash.sh`.
- One line: the new verdict, and if not blocked, "Next: /learn (learning kit), then /ship-feature $feature".
