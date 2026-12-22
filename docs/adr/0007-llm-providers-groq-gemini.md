# ADR-0007: Groq as primary LLM provider, Gemini Flash-Lite as fallback

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: added Groq token limits; marked Gemini figures unverified)
- **Revised:** 2026-12-22 (M3, spec 04): the answer chain is three Groq models in order, `openai/gpt-oss-120b`, `qwen/qwen3.8-27b`, `openai/gpt-oss-20b`, then Gemini 3.5 Flash Lite (`gemini-3.5-flash-lite`, replacing M0b's `gemini-2.5-flash-lite`, which allows only 20 requests a day). Each model has its own daily pool. Groq console limits verified 2026-12-21: 200,000 tokens and 100 requests per model per day (pools keep 80%: 160,000 and 80); Gemini: 500 requests per day (pool 400) and our own 1,000,000-token cap. Measured with `--suite llm` on 2026-12-22: **755.5 tokens per answer call** (n=2, `qwen/qwen3.8-27b`). So each Groq pool is bound by requests, not tokens (160,000 / 755.5 ≈ 211 calls, but 80 requests): **about 80 answered turns per Groq model per day, about 240 across the three, and about 640 with Gemini's 400**. Turns that abstain before the model cost nothing. The plan's ~30-35 turns per model was a token estimate; the sample is small, so M7's dashboard re-measures it from `llm_calls`.

## Context

There is no GPU, so LLMs must come from free API tiers. They need tool calling and structured output, and they must be fast enough to stream. Free-tier limits change often, and sources disagree, so every figure below is approximate. **The authoritative values are in each provider's console for our own account.**

| Provider / model (free) | RPM | RPD | TPM | TPD | Confidence |
|---|---|---|---|---|---|
| Groq `openai/gpt-oss-120b` | 30 | 1K | **8K** | **200K** | Two sources agree, one a scrape of Groq's rate-limits page. Confirm in the console. |
| Groq Llama 3.3 70B | 30 | 1K | ~12K | ~100K | **Unverified** (third-party only). |
| Gemini Flash-Lite | ~15 | ~500 | n/a | n/a | **Unverified until checked in AI Studio for our project.** |
| Gemini Flash | ~5 | ~20 | n/a | n/a | **Unverified until checked in AI Studio**; reports conflict (some say 1,500 RPD). |
| OpenRouter `:free` | 20 | 50 (1K after a $10 lifetime purchase) | n/a | n/a | From OpenRouter docs. |
| Cerebras | n/a | n/a | n/a | n/a | One-time $5 trial, not a free tier. |

Groq limits apply **per organization** and hit whichever threshold comes first. **Tokens, not requests, are the binding limit.** Take an illustrative ~3K tokens per LLM call (system prompt + up to 5 chunks + history + output). A turn makes a router call plus an answer call, so ~6K tokens per turn. 200K TPD is then only about **30-35 turns a day** per model, and 8K TPM allows roughly one turn every 45 seconds. This is an **estimate**; the real number is measured in M3 from the `llm_calls` table (`docs/02-roadmap.md`).

## Options considered

1. **Groq primary + Gemini Flash-Lite fallback.** Highest combined free daily volume, two independent vendors, both with tool calling.
2. **OpenRouter `:free` as the main source.** One key for many models, but 50 RPD without a top-up is too little.

## Decision

Use **Groq as the primary provider and Gemini Flash-Lite as the automatic fallback**, wired through ADR-0008:

- Exact model IDs live in config, not code, because free-tier model lists change. `openai/gpt-oss-120b` is the likely default answer model. A smaller, higher-TPD Groq model is preferred for the `router` role, to save the answer model's tokens.
- The evaluation judge uses a different provider from the answering model, to avoid self-grading bias.
- Each environment (dev, eval, demo) gets its own key or project, so quotas aren't shared.
- **Before the first milestone,** record the console-verified limits for each configured model (Groq Limits page, AI Studio rate-limit page) in `.env.example` comments. ADR-0018's budgets are derived from those values.

## Consequences and tradeoffs

- Token quotas are the binding constraint. Mitigations:
  - a **token-based** daily budget, counted per LLM call (ADR-0018)
  - short system prompts and top-5 chunks (reranker, ADR-0010)
  - cached eval responses, and the LLM eval runs only on demand (ADR-0020)
- The Prompt Guard detector (ADR-0015) shares Groq's org-level limits.
- Model behaviour differs between providers. Tests use a fake model (ADR-0021), and evals compare providers.
- Provider terms can change without notice. That's mitigated by the abstraction and the fallback.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Free tiers only, no card. |
| CPU / Windows laptop | No local inference. |
| Hiring signal | Multi-provider fallback and token-aware budgeting are production patterns. |
| Explainable | "Primary, fallback, judge: each set in config; budget in tokens." |

## Revisit when

Free limits change materially, the console-verified numbers differ from this table, or a provider drops tool calling from its free models.

## Sources

- https://console.groq.com/docs/rate-limits
- https://www.developersdigest.tech/rate-limits/groq , https://aipromptshub.co/limits/groq-rate-limits
- https://community.groq.com/t/what-are-the-rate-limits-for-the-groq-api-for-the-free-and-dev-tier-plans/42
- https://www.aifreeapi.com/en/posts/gemini-api-rate-limits-per-tier , https://imisofts.com/blog/gemini-api-free-tier-limits/
- https://openrouter.ai/docs/api/reference/limits
- https://inference-docs.cerebras.ai/support/rate-limits
