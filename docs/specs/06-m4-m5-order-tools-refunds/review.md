Verdict: APPROVED WITH SUGGESTIONS (recheck 2026-12-27: CR1-CR4 fixed, no new critical or high)
Reviewed-hash: e37db9b0a34062178b64b95a2046d203cce4a7bf
Date: 2026-12-27

## Must fix (critical and high)
None. No reviewer reported a critical or high finding.

## Test-strength findings (medium, from the author's request to check assertions)
- [x] CR1 / QR1 medium AC30 `backend/tests/integration/test_approvals_api.py`: the concurrent-decision test accepts 200 or `resume_in_progress`, so the 409 path is never hit deterministically and the test passes even without the lock.
- [x] CR2 medium AC19 `test_refund_graph.py`: `test_chat_cannot_approve_a_refund` bypasses the route and fixes the classifier to `question`, so the message text does not matter.
- [x] CR3 medium AC23 `test_cleanup.py`: never seeds refunds, approvals, tickets or tool_calls, so the cascade is untested.
- [x] CR4 medium: no test sends a refund for another customer's order number in the same tenant.
- [ ] QR2 medium AC26 `test_m4_m5_repo_acceptance.py`: proves the rule by grepping source and docs, not by behaviour.

## Other medium and low
- QR3 medium: long `refund_policy` and `notify_outcome` nodes. QR4 medium: leftover phase scaffolding (`GRAPH_PHASE`, stale comments). QR5-QR10 low (QR5: unused `own_runner` fixture).
- CR5-CR7 low: `<script>` reason checked only in storage and reject path does not assert zero `llm_calls`; two-admin scope test is sequential; R30 says an invalid claim "sees nothing" but the code returns 401.
- SR1-SR5 low: no rate limit on admin and demo routes; unbounded raw model args stored in `tool_calls` on a validation error; `GraphRunner.graph` and `.saver` public (could bypass the ownership guard); lock engine fails silently on a pooled host; every demo decision attributed to the shared demo admin.

## Not reviewed
The code reviewer did not read `test_refund_index.py`, `test_refund_policy.py`, `test_order_tools.py`, `test_graph_routing.py`, the frontend tests or the eval harness. No integration tests were run locally; CI run 52104014354 is the evidence.

## Reports
- [Code](review-code.md) · [Security](review-security.md) · [Quality](review-quality.md)
