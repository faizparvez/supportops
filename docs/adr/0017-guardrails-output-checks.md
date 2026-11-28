# ADR-0017: Deterministic output checks before anything reaches the customer

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

The brief requires checking the AI's output and an honest "I don't know" when the documents lack the answer. A self-check step is listed as a nice-to-have.

## Options considered

1. **Deterministic code checks** in an `output_guard` node.
2. **An LLM self-check** before sending. More flexible, but it doubles LLM calls against tight free quotas.

## Decision

Use **code checks now**:

- **Citation validation:** every cited chunk ID must be in the retrieved set for this turn. If there are no valid citations for a policy answer, the node replaces the answer with the "I don't know + offer a human" response.
- **Tool argument validation:** Pydantic schemas validate every tool argument, and invalid calls are rejected and logged.
- **Leak scan:** no other tenant's identifiers, no system-prompt echo, no unmasked PII (ADR-0016).

An LLM self-check is deferred as a nice-to-have.

## Consequences and tradeoffs

- Some unsupported claims inside an otherwise cited answer can slip through. Faithfulness is measured by eval (ADR-0020) to quantify this.
- Zero extra LLM calls per turn.

## Constraints check

| Constraint | How this decision meets it |
|---|---|
| Free | No extra calls. |
| CPU / Windows laptop | Negligible. |
| Hiring signal | Grounding enforcement in code. |
| Explainable | Simple, testable rules. |

## Revisit when

Faithfulness scores show a self-check would pay for its quota cost.

## Sources

- docs/00-product-brief.md (must-have and nice-to-have features)
