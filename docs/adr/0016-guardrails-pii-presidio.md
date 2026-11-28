# ADR-0016: PII masking with Presidio and the small spaCy model

- **Status:** Accepted
- **Date:** 2026-11-28
- **Revised:** 2026-11-28 (verification review: removed the incorrect claim that Presidio blocks Python 3.14)

## Context

The brief requires masking personal data. Customer messages, order data and tickets contain names, emails, phone numbers, addresses and possibly card numbers. PII must not leak into logs, traces (ADR-0019), or prompts that don't need it.

## Options considered

1. **Microsoft Presidio** (analyzer + anonymizer) with spaCy `en_core_web_sm` and custom recognizers. It combines NER with pattern recognizers and is extensible.
2. **Regex only.** Light, but misses names and addresses, and is brittle.

## Decision

Use **Presidio** with:

- `en_core_web_sm`, configured explicitly; the default large model is ~560 MB.
- Custom recognizers for order IDs, card numbers, phones and emails.
- Masking applied in three places:
  - before writing logs and traces
  - before sending text to the LLM where the raw value isn't needed
  - on output, as part of ADR-0017

Presidio 2.2.366 supports Python `>=3.11,<3.15`, so it works on both 3.13 (our choice, ADR-0001) and 3.14.

Masking happens **before** any text leaves our server, including the Groq-hosted injection detector (ADR-0015).

## Consequences and tradeoffs

- Adds RAM (spaCy small model) and some latency, measured in the first milestone.
- Some masking must be reversible inside a request, for example an order ID the tool needs. Tools receive the real values from state, not from masked text.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | Open source. |
| CPU / Windows laptop | Small spaCy model. |
| Hiring signal | Privacy engineering in LLM systems. |
| Explainable | "Detect, then replace, at well-defined boundaries." |

## Revisit when

Memory pressure forces a regex-only mode, or Presidio's recall on our recognizers is poor in eval.

## Sources

- https://pypi.org/project/presidio-analyzer (2.2.366)
- https://pypi.org/project/SpaCy/
