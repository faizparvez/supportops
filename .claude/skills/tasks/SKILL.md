---
name: tasks
description: Breaks an approved design into an ordered checklist of small, verifiable build tasks in docs/specs/NN-slug/tasks.md. Step 5 of the spec-driven workflow; runs in a subagent.
disable-model-invocation: true
argument-hint: '<NN-slug>'
context: fork
agent: spec-writer
background: false
---

Feature: $ARGUMENTS

1. `docs/specs/$ARGUMENTS/design.md` must exist; if not, reply "Run /design $ARGUMENTS first." and stop.
2. Read `spec.md`, `design.md` and `CLAUDE.md` (for the exact test, lint and run commands).
3. Write `docs/specs/$ARGUMENTS/tasks.md` using the template `.claude/skills/tasks/tasks-template.md` exactly.

Rules for the tasks:
- Each task is small (about 15-45 minutes of work), touches few files, and leaves the project working.
- Order: data and interfaces first, then core logic, then integration and UI. Security-critical rules get their failing test written first.
- Each task names its files, the requirement(s) it serves, and a **Verify** command from CLAUDE.md with the expected result.
- Group tasks into 2-4 phases; each phase ends at a point that can be committed.
- The last phase is always: run `/validate`, `/test-feature`, `/code-review-feature`, then `/learn` if the learning kit is installed.
- Don't invent commands: use the ones in CLAUDE.md.

Final message: at most 4 lines with the task count, the phases in one line, and "Next: /build $ARGUMENTS".
