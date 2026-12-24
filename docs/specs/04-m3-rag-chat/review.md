Verdict: APPROVED WITH SUGGESTIONS
Reviewed-hash: 6635bcc4a5da4508ff4e282d7644b17c01dcb4ec
Date: 2026-12-24

## Must fix (critical and high)
- None.

## Fixed after review (2026-12-24)
- [x] CR1 medium `chat/handler.py` an unexpected exception during the model call now ends the stream with one `error(internal)`
- [x] CR2 medium `tests/integration/test_answer_turn.py` the `internal` path is tested for the model call (broken chain builder; failed `ok` row). Retrieval and save failures: see CR9
- [x] CR9 low `tests/integration/test_answer_turn.py` retrieval, answer-save and abstention-save failures are tested (recheck 2)
- [x] CR10 low `tests/integration/test_answer_turn.py` a mid-stream failure proves tokens were reserved and given back; the weak check is removed (recheck 2)
- [x] SR1 low `chat/prompt.py` the question and history are fence-escaped like chunk text, and tokens are counted on the escaped text

## Deferred review findings
For the January list. Effort is a rough guess.
- QR1 medium (about an hour): the eval's `_abstains` and `Thresholds` duplicate `chat/abstain.py::abstain_reason`; call the production rule instead
- QR2 medium (about an hour): raw SQL outside the data layer (`api/chat.py` user lock, `llm/budget.py::_usage_today`); move it into `users.py` / `counters.py` with probes
- QR3 medium (minutes, but touches `api/chat.py`): starter questions parsed two different ways; use one `starter_questions()` helper (also closes CR5)
- QR4 medium (more): `answer_turn` is about 130 lines; split it into steps before M4 turns them into graph nodes
- CR3 low: `tracker.settle()` drops the reservation before the database write, so a failed write leaks tokens for the day
- CR4 low: an empty model answer sends `replace` with no `token` before it
- CR5 low: `_finish` doesn't type-check starter questions (fixed together with QR3)
- CR6 low: "Try again" saves the question twice in history
- CR7 low: every chat page visit creates a conversation; the 20/day cap ends in a generic error
- CR8 low: push, and confirm CI is green before `/ship-feature`
- CR11 low (minutes; recheck 2): the `_broken_ok_row` case no longer checks that the reserved tokens were settled
- SR2 low: the per-account login limit allows targeted admin lockout; record the trade-off in ADR-0018
- SR3 low: unchecked tokens are visible until `replace` (by design; revisit in M6)
- SR4 low: the per-IP chat counter is charged before the budget and 503 checks
- QR5 low: duplicated test helpers across chat integration tests
- QR6 low: `chatErrorMessage(null)` and the duplicated `Citation` type in the SPA
- QR7 low: `DAY` defined twice, missing docstrings, long eval functions

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)
