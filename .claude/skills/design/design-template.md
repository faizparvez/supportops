# Design NN: <Title>

- **Spec:** [spec.md](spec.md)
- **Status:** Draft | Approved
- **Date:** YYYY-MM-DD

## Summary
Two or three sentences: the approach, and why it is the simplest one that meets the spec.

## Components and files
| Component | Responsibility | Files (new or changed) | Requirements |
| --- | --- | --- | --- |

## Interfaces
Concrete signatures: functions and classes, HTTP routes (method, path, request, response, status codes), events, CLI commands. Enough detail to write tests against.

## Data changes
New or changed tables, columns, indexes, constraints and migrations, including the rollback. "None" if none.

## Flow
A mermaid sequence or flow diagram of the main path, then numbered steps including the error paths.

## Error handling
Each failure mode, what the user sees, and what is logged.

## Security, privacy and isolation
How each rule in the spec is enforced in code, and where.

## Test strategy
| Acceptance criterion | Test type (unit, integration, e2e) | What it checks |

## Alternatives considered
At most 2, each with why it was not chosen.

## Risks and constraints
Performance, cost, platform or quota risks, and the mitigation.

## ADRs needed
Significant decisions not covered by an existing ADR. "None" if none.

## Open questions
- **Q1** <question> Options: (a) ... (Recommended), (b) ...
