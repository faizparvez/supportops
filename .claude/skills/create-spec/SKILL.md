---
name: create-spec
description: Starts a new feature in the spec-driven workflow. Pulls main, creates and switches to the feature branch, and writes docs/specs/NN-slug/spec.md (requirements and testable acceptance criteria) via the spec-writer subagent, then asks the author the open questions.
disable-model-invocation: true
argument-hint: '<milestone or feature name>, e.g. "M1 auth and tenants" or "order lookup"'
allowed-tools: Read Glob Grep Bash(git status *) Bash(git branch *) Bash(git checkout *) Bash(git switch *) Bash(git pull *) Bash(git fetch *) Bash(git rev-parse *)
---

Feature request: $ARGUMENTS

Running this skill is the author's explicit request to create and switch to a feature branch.

## 1. Check
- If $ARGUMENTS is empty, reply "Usage: /create-spec <milestone or feature>, e.g. /create-spec M1 auth and tenants" and stop.
- Run `git status --porcelain`. If anything is uncommitted or untracked (ignore `docs/learning/`), stop and tell the user to commit or stash first.
- Base branch: `main` (or the one CLAUDE.md names).

## 2. Name it
- `NN` = the next number: one more than the highest `docs/specs/NN-*` folder, zero-padded to 2 digits (first feature `01`).
- `slug` = kebab-case, a-z 0-9 and `-`, at most 40 characters.
- `branch` = `feat/NN-slug`. If it exists (`git branch --list`), append `-2`, `-3`.
- Find the matching roadmap milestone in `docs/02-roadmap.md` if there is one. If the request covers a whole milestone that is clearly too big for one branch (more than about a day of work or more than 3 subsystems), suggest splitting it and ask which part to spec first.

## 3. Branch
```
git checkout main
git pull --ff-only
git checkout -b feat/NN-slug
```
If the pull fails, stop and show the error.

## 4. Write the spec
Use the **spec-writer** subagent with this task:
"Write `docs/specs/NN-slug/spec.md` for: <request>. Roadmap milestone: <ID and title, or 'none'>. Use the template `.claude/skills/create-spec/spec-template.md` exactly. Base requirements on the roadmap entry, the architecture doc and the ADRs; check the code it touches; check `docs/specs/` for overlap. Acceptance criteria must each be verifiable by a test or a command. Put genuine author decisions under Open questions."

## 5. Ask the open questions
Grep `spec.md` for `## Open questions` and read only from there to the next `##`. If there are questions, ask them with AskUserQuestion (at most 4 per call). Then edit `spec.md` yourself: replace each question with "Decided: <answer>" and apply it to the requirements it affects. Set `Status: Draft`.

## 6. Report (at most 6 lines)
```
Branch:  feat/NN-slug
Spec:    docs/specs/NN-slug/spec.md
Title:   <title>
```
Then: "Review the spec (with your mentor if you use one). When it's right, set Status: Approved, then run `/primer <topic>` (learning kit) and `/design NN-slug`." Never paste the spec into chat.
