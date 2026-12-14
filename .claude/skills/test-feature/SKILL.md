---
name: test-feature
description: Writes acceptance tests for a feature from its spec (test-writer subagent), then runs and diagnoses them (test-runner subagent), which writes docs/specs/NN-slug/test-report.md. The Testing stage of the spec-driven workflow.
disable-model-invocation: true
argument-hint: '<NN-slug>'
allowed-tools: Read Glob Grep
---

Feature: $ARGUMENTS. `docs/specs/$ARGUMENTS/spec.md` must exist, or stop: "Spec not found."

1. **Write tests.** Use the **test-writer** subagent: "Write acceptance tests for feature `$ARGUMENTS` from `docs/specs/$ARGUMENTS/spec.md` and the interfaces in `design.md`. Follow CLAUDE.md's test layout and commands. Cover every acceptance criterion. Don't derive expected results from the implementation." If it couldn't write tests, say why and stop.

2. **Run them.** Use the **test-runner** subagent: "Run the tests just written for `$ARGUMENTS` (files: <from step 1>), then the full suite once for regressions, using CLAUDE.md's commands. Classify every failure against `docs/specs/$ARGUMENTS/spec.md`. Write the report to `docs/specs/$ARGUMENTS/test-report.md`."

3. **Report** in at most 5 lines: the counts and the failures by type. All passing: "Next: /code-review-feature $ARGUMENTS". Failures: ask "Fix the code bugs now?" and fix only after a yes, reading just the failing tests' sections of the report. If the spec itself is wrong, stop and say so.
