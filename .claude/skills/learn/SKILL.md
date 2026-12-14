---
name: learn
description: Write the permanent learning note for work just finished on this branch, in a separate subagent so the main session stays small. Run at the end of every feature (after implementation and tests, before push), or after a planning/design session.
argument-hint: '[optional topic name; defaults to the current branch]'
context: fork
agent: general-purpose
background: false
allowed-tools: Read Grep Glob Write Edit Bash(git log *) Bash(git status *) Bash(git diff *) Bash(git rev-parse *)
---

You are writing a permanent learning note. You do NOT see the main conversation, so gather everything from files and git. Topic: $ARGUMENTS (if empty, use the current branch name).

## Gather facts first (never write from memory)

1. Read `docs/learning/PROFILE.md` (learner level and goal) and `.claude/learning.conf` (`CODE_DIRS`, `BASE_BRANCH`, `NOTES_DIR`; defaults `backend frontend eval`, `main`, `docs/learning`).
2. Get the branch with `git rev-parse --abbrev-ref HEAD`. Run `git status`, `git diff <BASE_BRANCH>...HEAD --stat` and `git log <BASE_BRANCH>..HEAD --oneline`. Include uncommitted changes.
3. Read `<NOTES_DIR>/.decisions-log.md` if it exists: the main session appends the decisions it made while building. Use the lines for this branch.
4. Read EVERY changed file in full, including tests and changed docs. Read the spec, plan, primer (`<NOTES_DIR>/primers/`) and ADRs these changes implement, if they exist.
5. Read `<NOTES_DIR>/INDEX.md` for the next number and `<NOTES_DIR>/GLOSSARY.md` so you only add new terms.

## Choose the note type

- **Feature note** (the branch changed files under `CODE_DIRS`): `<NOTES_DIR>/features/NN-<slug>.md`, sections 1-11.
- **Decisions note** (only docs or plans changed): `<NOTES_DIR>/decisions/NN-<slug>.md`, sections 1-4 and 8-11.
- **Planning note** (topic is `planning`, or the branch has no diff against the base): write a decisions note named `NN-planning.md` from the planning docs instead of the diff: `docs/00-product-brief.md`, `docs/plans/`, `docs/adr/` and the top-level design docs in `docs/` (architecture, roadmap, eval plan, portfolio map). Include the review findings that changed the plan. In section 4 cover EVERY decision: the problem, the options, what was chosen, what was given up, an everyday analogy, a 2-sentence interview answer.

Start the note with exactly this front matter (the push gate looks for the `branch:` line):

```
---
branch: <exact branch name>
date: <YYYY-MM-DD>
---
```

## Sections

1. **Summary**: 3-4 sentences: what someone can do now that they could not before.
2. **Why it exists**: the problem, and what would go wrong without it.
3. **Concepts explained from scratch**: for each: plain definition, analogy, where it appears in OUR code (file and function names), common misconception. Link glossary terms.
4. **Technology and decisions**: table: choice | why | alternative rejected and why | ADR or doc link | tradeoff. Include decisions from the decisions log and any others the code shows; say which deserve an ADR.
5. **How it works end to end**: a mermaid diagram plus a step-by-step trace of one concrete request or data flow through the real function names.
6. **File-by-file walkthrough**: for each changed or new file: purpose, then each public function or class: what it does, inputs and outputs, why it exists, any gotcha. For the 3 most important functions, walk through the logic in order.
7. **Failure modes and tests**: what can go wrong, how the code handles it, what each test proves and does not prove.
8. **Limitations**: what is simplified, and what would change at real scale.
9. **Interview questions**: 10 questions with strong 2-5 sentence answers. At least 3 "why X and not Y", 2 "what breaks if...", and 1 that honestly probes a weakness.
10. **60-second explanation**: a script to say out loud, plus 2-3 resume bullet candidates using only claims true of the code. No invented metrics.
11. **Explain it back**: 5 prompts to answer from memory, with no answers given.

## Then update

- Add a row to `<NOTES_DIR>/INDEX.md`: number, type, topic, note link, date, one-line takeaway.
- Add every NEW term to `<NOTES_DIR>/GLOSSARY.md`, alphabetically, in plain words, with the note it first appeared in.
- In `<NOTES_DIR>/.decisions-log.md`, delete the lines for this branch (they now live in the note).

## Rules

- Accuracy over polish: everything must match what you read. Mark inferences "(inferred)" and anything unchecked "(verify)".
- Plain words first, jargon second, at the level in PROFILE.md. Dense and specific: no filler, no line-by-line restating of code.
- Do not run git commands that change anything (no add, commit, checkout, switch, branch, push).

## Final message

Your final message is returned to the main conversation, so keep it to at most 5 lines: the note path, the 3 things to understand best, and any decision that should become an ADR. All teaching content goes in the file, never in the message.
