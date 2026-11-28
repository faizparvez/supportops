# ADR-0015: Layered prompt-injection defence

- **Status:** Accepted. Groq-hosted Prompt Guard 2 confirmed by the author 2026-11-28.
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review). **The default detector changed from local ONNX Prompt Guard 2 to the Groq-hosted `meta-llama/llama-prompt-guard-2-22m`.** The author confirmed the Groq backend on 2026-11-28.

## Context

The brief requires resisting prompt injection **in user messages and in uploaded documents**. No classifier is perfect, so the real protection must be structural, with detection as an extra layer. Attack resistance is measured in evaluation (ADR-0020).

Llama Prompt Guard 2 22M is a small injection/jailbreak classifier, available two ways:

- **Locally:** Hugging Face weights under the Llama licence, needing an ONNX export to avoid PyTorch.
- **Hosted:** on Groq as `meta-llama/llama-prompt-guard-2-22m`. It is labelled a **Preview** model, has a **512-token** context, costs $0.03 per 1M tokens on paid tiers, and is **30 RPM** on our tier.

## Options considered

1. **Structural controls + Prompt Guard 2 22M as the detector**, through one of two backends:

| Factor | Local ONNX | Groq API |
|---|---|---|
| RAM / CPU on host | Adds model RAM and CPU; matters on the small Render instance | None |
| Setup | Accept the Hugging Face Llama licence + verify an ONNX export | Uses the Groq key we already have |
| Latency | Local inference, no network | **Network hop** on every chat message and every ingestion window |
| Throughput | CPU-bound only | **30 RPM**, shared with Groq's org limits; ingestion must throttle (ADR-0006) |
| Availability | Always | **Preview model**: may change or be withdrawn without notice |
| Data | Stays on our server | **User text and document chunks go to a third party**; Presidio masks PII first (ADR-0016) |
| Context | 512 tokens | 512 tokens |

2. **LLM Guard scanners.** A broad scanner suite, but one October 2026 comparison reports the project is archived (unconfirmed).

## Decision

Use **layered defence**:

1. **Structural controls (the real guarantees):**
   - Retrieved text is fenced as untrusted data and never gets instruction authority.
   - Tools are scoped in code to the session's tenant and customer (ADR-0013).
   - Risky actions require human approval (ADR-0011).
   - The system prompt contains no secrets.
2. **Detection: Prompt Guard 2 22M, default backend = Groq API.**
   - It needs no host RAM, no licence step and no ONNX work.
   - It scores user messages at chat time and chunks at ingestion. Flagged chunks are quarantined, not indexed.
   - The backend is set by `PROMPT_GUARD_BACKEND=groq|local|heuristic`.
   - **512-token windowing (both backends):** text longer than 512 tokens is split into overlapping windows. A message or chunk is flagged if any window is flagged.
   - **Rate limiting (Groq backend):**
     - A client-side token bucket stays under 30 RPM, with chat given priority over ingestion.
     - HTTP 429 is retried with exponential backoff + jitter, honouring `Retry-After`.
     - At chat time, if the detector is still unavailable after a short retry budget, fall back to the heuristic check for that message rather than blocking the user.
3. **Fallback:** `heuristic`, meaning patterns plus a cheap LLM classification call, for when Prompt Guard is unavailable.

## Consequences and tradeoffs

- **Large documents index slowly.** At 30 RPM, scanning runs at about 30 windows a minute, so a 300-window document needs ~10 minutes (ADR-0006). That's acceptable: the demo corpus is small and visitors can't upload.
- Chat latency gains one network round-trip per message.
- Sending text to Groq is a third-party data flow. That's acceptable for fictional demo data, with PII masked first, and it's documented for any real deployment.
- Preview status means the model could disappear. The switch-over plan is `local` (on Oracle or once memory allows), then `heuristic`.
- False positives on legitimate messages lead to a polite refusal plus an offer of a human, and are logged for review.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Groq free tier; open-weight model for the local option. |
| CPU / Windows laptop | Hosted by default; 22M params if local. |
| Hiring signal | Defence in depth; explicit local-vs-hosted tradeoff analysis. |
| Explainable | "Detection is a layer; permissions are the wall." |

## Revisit when

- Groq removes or changes the preview model, or the 30 RPM limit throttles ingestion or chat noticeably: switch to `local`.
- The author chooses the local backend.
- Eval attack-block rates are poor.

## Sources

- https://console.groq.com/docs/model/meta-llama/llama-prompt-guard-2-22m
- https://developer.meta.com/ai/docs/model-cards-and-prompt-formats/prompt-guard/
- https://console.groq.com/docs/rate-limits
- https://dev.to/james_oconnor_dev/i-put-6-llm-guardrail-tools-inline-and-measured-what-they-cost-me-here-is-the-latency-vs-recall-433g
- https://www.premai.io/blog/production-llm-guardrails-nemo-guardrails-ai-llama-guard-compared/
