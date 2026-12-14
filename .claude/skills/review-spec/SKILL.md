---
name: review-spec
description: Independent review of a feature's spec or design before building, by a subagent that checks completeness, testability, consistency with the roadmap, architecture and ADRs, and risks. Writes findings to the feature folder.
disable-model-invocation: true
argument-hint: '<NN-slug> spec | design'
arguments: [feature, target]
context: fork
agent: general-purpose
background: false
---

Review the **$target** of feature **$feature** with fresh eyes. You did not write it; find what is wrong or missing.

- `spec` → review `docs/specs/$feature/spec.md`.
- `design` → review `docs/specs/$feature/design.md` against its `spec.md`.
- Missing feature or file, or a target other than these two → reply "Usage: /review-spec <NN-slug> spec|design" and stop.

Read `CLAUDE.md`, the roadmap entry for this feature in `docs/02-roadmap.md`, the relevant parts of `docs/01-architecture.md`, and the ADRs the document cites.

## Check
1. **Completeness**: every roadmap task and acceptance criterion for this milestone is covered or explicitly out of scope.
2. **Testability**: every acceptance criterion can be checked by a test or command; vague words ("fast", "secure", "user-friendly") are replaced by checks.
3. **Consistency**: no contradiction with the brief, architecture, ADRs or CLAUDE.md constraints.
4. **Security and isolation**: who may do what, enforced in code.
5. **Risk**: failure and recovery paths, things that break over time, and whether the riskiest part comes first.
6. **For design only**: every requirement maps to a component, a file and a test; interfaces are concrete (signatures, routes, schemas); migrations and rollbacks are covered; any new dependency is justified and fits the constraints (check official docs for versions and limits, and cite them).

## Write `docs/specs/$feature/$target-review.md`
- First line: `Verdict: approve | approve with fixes | rework`
- A table: ID | Severity (error / gap / nit) | Finding | Where (section) | Suggested fix.
- "Looks good": 2-3 specific strengths.

Change nothing else. Your final message: at most 5 lines with the verdict, counts by severity and the top 3 findings. Then "Apply fixes by telling Claude which IDs to apply to $target.md."
