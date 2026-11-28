# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

SupportOps: a multi-tenant AI customer-support platform (portfolio demo). Businesses upload documents and connect orders/tickets data; their customers chat with an AI that answers with citations, looks up real account data, and takes simple actions (create ticket, request refund, escalate). Demo tenant: "Veloura Outfitters" (clothing/sneaker store, ~30 sample orders). A tiny second tenant (a project-management app) exists only to prove cross-tenant isolation.

The full product brief is `docs/00-product-brief.md`. Read it before making design decisions. Do not contradict it without asking. Other planning docs live in `docs/` (ADRs in `docs/adr/`, plan and roadmap in `docs/01-*` onward) once created.

## Current state

Planning stage. No stack chosen yet, so no build/test commands. Update the Commands section as soon as tooling exists.

## Environment (hard constraints)

- Dev machine: Windows 11, Intel i5-1235U, 16 GB RAM, NO dedicated GPU, ~290 GB free disk.
- The user types in PowerShell; YOU run commands in Git Bash. Write all commands, scripts and docs bash-compatible. No PowerShell-only syntax in scripts.
- Windows pitfalls: forward slashes in paths, LF line endings (`.gitattributes` enforces this), avoid symlinks, avoid heavy background services and file watchers.
- Everything must be FREE to build and run (free tiers, open source, local CPU models).
- No GPU: embeddings and rerankers must be small CPU models. LLMs come from free API tiers behind a provider abstraction (swappable, never hardcoded to one vendor).
- Keep RAM low: no more than ~2 heavy local services at once. Prefer hosted free-tier Postgres over Docker Desktop unless an ADR says otherwise.
- Installed Python is 3.14.10. Before adding any dependency, check it has Windows wheels and supports the Python version in use. If not, say so and propose 3.12 or 3.13 (installed alongside 3.14 via `py -3.12`).

## Python

- The virtual environment is `venv/` at the repo root (gitignored). Never install packages globally.
- Never activate it (shell state does not persist between your commands). Always call it directly in Git Bash style:
  `venv/Scripts/python -m pip install ...`, `venv/Scripts/python -m pytest`, `venv/Scripts/python -m <tool>`.
- Keep dependencies pinned in the project's dependency file so setup is reproducible.

## Architectural requirements (from the brief)

- **Tenant isolation is a hard invariant.** Each company's documents and data are fully separate; customers see only their own company's and their own data. Verified by an automated test.
- **Roles:** admin (uploads docs, approves/rejects risky actions, monitors) and customer (chats).
- **Grounded answers.** Answers come from the tenant's documents with citations, streamed to the client. If the documents lack the answer, say so and offer a human. Never invent.
- **Conversation workflow.** A stateful graph (not a single prompt) classifies intent (question, order issue, refund, complaint), routes to the right handler, can pause/resume, and can hand off to a human.
- **Tools:** order lookup, list orders, create ticket, request refund, escalate.
- **Human approval is enforced in code, not only in prompts.** Refunds pause until an admin approves or rejects. The AI can never move money; refunds are mocked. Every step is logged.
- **Ingestion** (PDF, Markdown, web pages) runs as background jobs with statuses: queued, processing, indexed, failed.
- **Safety:** prompt-injection resistance (user messages and uploaded documents), PII masking, output checking, rate limiting.
- **Evaluation:** a fixed test set (retrieval with known sources, action scenarios, attacks) is rerun on every change; publish retrieval quality, faithfulness, tool/approval correctness, and attacks blocked.
- **Admin dashboard:** conversations, tool-call log, approvals queue, cost, response time.

## Working rules

- Plan before coding on any milestone-sized task, and wait for approval.
- Build in small vertical slices: one feature = one branch = tests + docs + commit.
- Write tests first for tenant isolation, approvals, and guardrails.
- Security rules (tenant scoping, approvals) live in code, never only in prompt instructions.
- Never commit secrets. Use `.env` (gitignored) and keep `.env.example` current.
- Record every significant technical decision as an ADR in `docs/adr/` (context, options, decision, tradeoffs).
- After each feature, add a short note in `docs/learning/` (how it works, key tradeoffs, likely interview questions).
- The author is a student who must explain every part in interviews: prefer clear, idiomatic code over clever abstractions, and briefly explain non-obvious choices.

## Out of scope

Real payments/refunds, voice, enterprise features (SSO, billing, compliance), fine-tuning, high-concurrency scale. The public demo has one-click login, strict usage limits, and no visitor uploads.

## Commands

(To be filled in after scaffolding: install, run, test, lint, eval.)

# SupportOps: project rules

Read docs/00-product-brief.md for the product. Never contradict it without asking.

## Environment (hard constraints)
- Dev machine: Windows 11, 12th-gen i5-1235U, 16 GB RAM, NO dedicated GPU, ~290 GB free disk.
- I use PowerShell myself; YOU run commands in Git Bash (bash). Write all commands,
  scripts and docs in bash-compatible form. No PowerShell-only syntax in scripts.
- Everything must be FREE to build and run (free tiers, open source, local CPU models).
- No GPU: embeddings/rerankers must be small CPU models; LLMs via free API tiers
  behind a provider abstraction (swappable, never hardcoded to one vendor).
- Keep RAM use low: no more than ~2 heavy local services at once.

## Working rules
- Tests first for tenant isolation, approvals, and guardrails.
- Security rules (approvals, tenant scoping) are enforced in CODE, never only in prompts.
- Never commit secrets. Use .env (gitignored) and keep .env.example up to date.
- Record every significant decision as an ADR in docs/adr/ (context, options, decision, tradeoffs).
- After each feature, add a short "how it works / interview talking points" note in docs/learning/.
- I am a student who must explain every line in interviews: prefer clear, idiomatic code over clever abstractions, and explain non-obvious choices briefly.

## Commands
(Filled in after scaffolding: run, test, lint, eval.)