---
name: validate
description: Validates a built feature against its spec. Runs the project's full checks (lint, types, all tests) and proves each acceptance criterion with evidence, in a subagent. Writes docs/specs/NN-slug/validation.md. Step 7 of the spec-driven workflow.
disable-model-invocation: true
argument-hint: '<NN-slug>'
context: fork
agent: general-purpose
background: false
---

Validate feature **$ARGUMENTS**. You do not fix anything; you check and report.

1. Read `CLAUDE.md` (the Commands section), `docs/specs/$ARGUMENTS/spec.md` and `tasks.md`. If the spec is missing, reply "Unknown feature: $ARGUMENTS" and stop.
2. Check every build task in `tasks.md` is ticked; list any that aren't.
3. Run the project's full checks exactly as CLAUDE.md gives them: lint, format check, type check, the full test suite, and the frontend checks if the project has a frontend. Report each as one line: pass or fail with the key error lines.
4. For each acceptance criterion, find **evidence**: the test that proves it (name and result), or a command you ran and its output (for example an HTTP call to the dev server, a query, a CLI run). Start servers in the background and stop them afterwards. No evidence means "not proven".
5. Look for regressions: tests that passed on main and now fail, or skipped tests that hide gaps.

Write `docs/specs/$ARGUMENTS/validation.md`:
```
Result: PASS | FAIL
Date: YYYY-MM-DD

## Checks
| Check | Command | Result |

## Acceptance criteria
| AC | Evidence | Result |

## Problems
<numbered list with file:line and the likely cause, or "None">
```
Final message: at most 4 lines with the result, failing checks, unproven criteria, and "Next: /test-feature $ARGUMENTS" if PASS, or "Fix the problems, then re-run /validate $ARGUMENTS".
