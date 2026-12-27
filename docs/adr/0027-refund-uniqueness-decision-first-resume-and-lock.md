# ADR-0027: Refund uniqueness, decision-first resume and the conversation lock

- **Status:** Accepted
- **Date:** 2026-12-27
- **Refines:** ADR-0011 (human approval enforced in code, ownership guard), ADR-0026 (graph runtime)

## Context

M5 lets the AI start a refund that a human decides. Three things can go wrong, and each one must be impossible in code, not unlikely in practice:

- Two refunds for one order (a double click, two conversations, a replayed turn).
- An admin's decision lost or applied twice, because the graph resume fails, runs twice or runs while the customer is chatting.
- Two writers on one conversation thread (a customer turn and an admin resume).

Constraints: one Postgres (Neon) for everything (ADR-0003), the checkpoint tables sit outside RLS (ADR-0011), the AI may never move money (refunds are mocked), and `LangGraph` re-runs a node from its start after an interrupt.

## Decision

**1. One open refund per order, enforced by an index.** `refunds` has a partial unique index `uq_refunds_one_open (tenant_id, order_id) WHERE status IN ('requested', 'approved', 'executed')`. `request_refund` inserts with `ON CONFLICT ... DO NOTHING RETURNING id`, so the database decides the race, not a read-then-write check. A `rejected` refund is not open, so the customer may ask again.

**Rule 5 of the policy is revised to match the index.** It reads: *no `requested`, `approved` or `executed` refund exists for the order in any conversation, except this conversation's own `requested` refund (replay)*. The exception exists because a turn that died after `request_refund` committed is re-run, and its own pending refund must not block it. An `approved` or `executed` refund of the same conversation still fails the rule. The node also has a re-entry check that runs before the policy, so a late replay of an already decided refund continues to the gate instead of failing the time rules.

**2. Decision first, resume second.** `refunds/decisions.py::decide` commits the decision (`UPDATE approvals ... WHERE status = 'pending'` and the refund's `requested` to `approved`/`rejected`) in its own transaction **before** it touches the graph. That row is the audit record and the only thing `execute_mock_refund` trusts. If the resume then fails, the decision stays, the response is 503 `resume_failed`, the queue shows the row with Retry (`completed_at IS NULL`), and repeating the same decision finishes the job. The opposite decision is 409 `already_decided`. A repeat after completion is 200 with no lock and no graph work.

**3. A session advisory lock on a separate `NullPool` engine.** `pg_try_advisory_lock(hashtextextended('conversation:' || id, 0))` is taken after the cheap refusals (404, 409 status, rate limit) and held for the whole turn or resume. The loser gets 409 `conversation_busy` (customer) or `resume_in_progress` (admin). The lock lives on its own connection from `build_lock_engine` (`NullPool`, app role, direct host), never on the app pool: a turn needs pool connections for its queries, and taking both from one pool would let ten concurrent turns hold every connection and wait forever. Closing the connection frees the lock, so a crash cannot leave one behind. Safety nets: release in the stream's `finally`, again in a response background task (idempotent), and `idle_session_timeout = 10min` set on the lock connection.

**4. Resume finishes a dangling step, then the interrupt.** `GraphRunner.resume` continues only refund nodes (`REFUND_NODES`) and only when the pending step belongs to this approval. If a customer turn died after the request committed but before the gate, `astream(None)` runs that step, and the same call then wakes the interrupt, so one approve still executes the refund. Any other pending step belongs to a later customer turn, and an admin's request never runs it (`already_finished`). The wake-up payload carries no decision: the nodes read the approval row.

**5. "Finished" comes from the checkpoint.** `is_finished` is true when the thread has no pending step and no interrupt, read from LangGraph's own state, not from a flag we keep.

**6. Idempotent nodes and `completed_at`.** `execute_mock_refund` flips `approved` to `executed` with `WHERE status = 'approved'` and writes its audit row in the same transaction, so a second run updates nothing and writes nothing. `notify_outcome` sets `approvals.completed_at` once (`WHERE completed_at IS NULL RETURNING ...`); only the run that gets a row back saves the outcome message and restores the conversation's `prior_status`. `completed_at` is what the queue filters on and what the retry logic reads.

**7. Retry semantics.** A failed resume is never rolled back: the admin's decision was made, and undoing it would let a second decision differ from the first. Every retry is the same request, and each step in it is safe to repeat.

## Alternatives considered

- **A check in code (`SELECT` open refunds, then `INSERT`).** Two requests can both pass the check. Rejected: only the index closes the race.
- **One transaction for the decision and the resume.** The graph writes through its own pool and connection, so one transaction cannot cover both. A failure would also lose the decision. Rejected.
- **A transaction-level advisory lock.** It would have to be held on a pooled connection for the whole stream. Rejected for the pool starvation described above.
- **A status column as the lock (`resuming`).** A crash leaves it set forever and needs a cleanup job. The session lock frees itself.
- **A message queue for the resume.** Another service for one low-volume path. Rejected (ADR-0003).

## Tradeoffs

- One lock connection per running turn: bounded by the per-IP limits and the turn's duration, but not by a hard cap.
- The unique index is per order, not per `(order, item)`. A partial refund of one item blocks a second refund of another item on the same order. Accepted for the demo; the policy refunds the whole eligible order.
- A decision whose resume keeps failing stays in the queue until an admin retries it. There is no automatic retry job.

## Revisit when

Partial refunds or several admins per tenant at real volume, or a hard cap on concurrent turns is needed.

## Sources

- PostgreSQL docs: [advisory locks](https://www.postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS), [partial indexes](https://www.postgresql.org/docs/current/indexes-partial.html), [idle_session_timeout](https://www.postgresql.org/docs/current/runtime-config-client.html#GUC-IDLE-SESSION-TIMEOUT).
- LangGraph docs: interrupts and `Command(resume=...)`.
