---
name: build
description: Implements a feature by working through docs/specs/NN-slug/tasks.md in order, verifying and ticking each task, and stopping at phase boundaries. Step 6 of the spec-driven workflow.
disable-model-invocation: true
argument-hint: '<NN-slug> [task range, e.g. T1-T4 | phase 2 | next]'
arguments: [feature, scope]
allowed-tools: Read Glob Grep Edit Write
---

Feature: **$feature**. Scope: **$scope** (empty means the next unticked phase).

## Before you start
- `docs/specs/$feature/tasks.md` must exist; if not, "Run /tasks $feature first."
- The current branch must be the feature's branch (`git rev-parse --abbrev-ref HEAD`). If you're on `main`, stop: never build on main.
- Read `tasks.md`, `design.md`, the relevant part of `spec.md`, and `CLAUDE.md`. Read source files only as each task needs them.

## For each task in scope, in order
1. Implement exactly what the task says, following the design and CLAUDE.md. For security-critical rules, write the failing test first.
2. Run the task's **Verify** command. If it fails, fix and re-run (at most 3 attempts), then stop and explain.
3. Tick the box in `tasks.md` (`- [x]`).
4. If you made a non-obvious choice and `docs/learning/` exists, append one line to `docs/learning/.decisions-log.md`: `<branch> | <decision> | <why> | <alternative rejected>`.
5. Report the task in one line: `T3 done: <what> — verify passed`.

## Stop and ask when
- The design is wrong or incomplete for a task: propose the change to `design.md` and wait.
- A task needs a new dependency, a schema change or a decision not in the design.
- You finish the scope or a phase: give a 3-line summary (tasks done, verify results, anything the author should look at), then suggest committing that phase (for example `git add -A; git commit -m "feat(<area>): <phase>"`, run by the author or by you if asked).

## Rules
- Don't skip ahead, don't reorder tasks, and don't change the spec without asking.
- Don't create, switch or push branches.
- Keep chat output short; no long code dumps. The diff is the record.
- Progress lives in `tasks.md`, so suggest `/clear` before the next phase; the next `/build $feature` picks up at the first unticked task.
- When every build task is ticked: "Build complete. Next: `/clear`, then `/validate $feature`."
