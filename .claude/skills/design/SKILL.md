---
name: design
description: Writes the technical design for an approved feature spec (components, interfaces, data changes, flows, error handling, test strategy) via the spec-writer subagent, then asks the author the open questions. Step 3 of the spec-driven workflow.
disable-model-invocation: true
argument-hint: '<NN-slug> [notes]'
allowed-tools: Read Glob Grep
---

Feature and notes: $ARGUMENTS (the first word is the feature folder, for example `03-order-lookup`; the rest are the author's notes).

## 1. Check
- `docs/specs/<feature>/spec.md` must exist. If not: "Run /create-spec first."
- If its Status is not `Approved`, ask whether to continue anyway.
- If `design.md` already exists, ask whether to redo it.

## 2. Write the design
Use the **spec-writer** subagent with this task:
"Write `docs/specs/<feature>/design.md` from `docs/specs/<feature>/spec.md`, using the template `.claude/skills/design/design-template.md` exactly. Author's notes: <notes or 'none'>. Read the code the feature touches and follow the existing structure and the ADRs. Every requirement must map to a component, the files that change, and a test. Prefer the simplest design that meets the spec. If a decision is significant and not covered by an ADR, say so in 'ADRs needed'. Put genuine author decisions under Open questions."

## 3. Ask the open questions
Grep `design.md` for `## Open questions` and read only that section. Ask with AskUserQuestion (at most 4 per call), then record each answer in `design.md` as "Decided: ..." and apply it where it matters. If 'ADRs needed' lists anything, offer to write those ADRs now.

## 4. Report (at most 5 lines)
The design file path, the components touched in one line, and: "Review the design (optionally `/review-spec <feature> design`, or with your mentor). Then run `/tasks <feature>`." Never paste the design into chat.
