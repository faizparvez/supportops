## Security review: 06-m4-m5-order-tools-refunds
Verdict: APPROVED WITH SUGGESTIONS

Scope: the diff `.claude/sdd/tmp/06-m4-m5-order-tools-refunds.diff`, plus `chat/ownership.py` and `auth/dependencies.py` for context. I did not run any tests. I read the approvals, scope, resume, lock and isolation tests as evidence for the controls below, and they match the code.

Nothing here is exploitable for data leak, takeover or money movement. The main controls hold:
- RLS is forced on the new tables.
- Composite foreign keys include the tenant.
- The `mock` check constraint makes real refunds impossible.
- The decision comes from the approval row, never from the resume payload.
- The demo admin's scope is read from a signed claim and re-checked against the database.

### Findings
| ID | Severity | File:line | Issue | How an attacker could use it | Fix (code) |
|----|----------|-----------|-------|------------------------------|------------|
| SR1 | low | `api/approvals.py:528-642`, `api/demo.py:1049-1115` (diff lines) | The public demo admin can reach `GET /admin/approvals` and `POST .../decision`, and `/demo/admin` and `/demo/back-to-customer` are open to any visitor. None of these has its own rate limit. Only chat and history polling are limited. A decision that passes `_load` opens a fresh `NullPool` connection for the lock (`chat/lock.py`). | A visitor loops over their own valid approval id, or the list route, to burn Neon connections and compute. The scope limits the data, but not the request volume. The risk is availability on the free tier, not disclosure. | Add a per-IP counter like `count_conversation_poll`, for example `admin_ip_minute`, as a dependency on the approvals router. Call it before `_load`. |
| SR2 | low | `graph/tools.py:4595-4604` (diff) | When validation fails, `logged_args = cleaned` stores the model's raw arguments in `tool_calls.args`. There is no size or type bound. A prompt-injected model can write arbitrary JSON into the audit table, and the admin audit view will show it later. | An attacker tells the model to call `lookup_order` with a huge or odd payload. This bloats the table and puts attacker-chosen text in front of admins. The text is rendered by React, so there is no XSS. | On `ValidationError`, log only `{"invalid": True, "keys": sorted(cleaned)[:10]}`. Alternatively, truncate with `json.dumps(cleaned)[:500]`. |
| SR3 | low | `graph/runner.py:4117-4127` (diff) | `GraphRunner.graph` and `.saver` are public, so any future code can call `graph.aget_state(...)` with a raw thread id and skip the ownership guard. The checkpoint tables have no RLS, and the app role has full DML on them. The docstring explains this, but only a test enforces it. | A future endpoint author reads another tenant's conversation from the checkpoint by passing a UUID. Today this is not reachable. | Keep `test_graph_boundary.py` and extend it to fail if any module outside `graph/` and `refunds/decisions.py` touches `runner.graph` or `runner.saver`. Prefer underscore-prefixed attributes, with a test-only accessor. |
| SR4 | low | `chat/lock.py:1571-1594` (diff), `main.py` lock engine | The lock needs a session-level advisory lock, which works only on a direct Postgres connection. The lock engine uses `APP_DATABASE_URL`. If someone sets a PgBouncer (`-pooler`) host there, the lock is silently ineffective. Only the checkpoint URL is documented as "direct" in `.env.example`. The runbook does say to use the direct host for `APP_DATABASE_URL` too. | This is a misconfiguration, not an attack. If it happened, two concurrent resumes could run. The database still stops double execution (the `status='approved'` conditional UPDATE and `completed_at`), so the damage is a duplicate or failed step, not a double refund. | Fail fast in `build_lock_engine`, or log a warning, when the host contains `-pooler`. Add the "direct host" note to the `APP_DATABASE_URL` comment in `.env.example`. |
| SR5 | low | `api/demo.py:1049`, `approvals_repo.decide` | Every demo visitor decides as the same shared admin user, so `approvals.decided_by` does not tell visitors apart. This does not matter for the public demo. It would matter if the shared admin were ever used for real approvals. | Not exploitable. An audit-trail weakness, specific to the demo. | Keep as is, and add one line to ADR-0027: "demo decisions are attributed to the shared demo admin". |

### Checks that passed
- Injection:
  - All new SQL goes through SQLAlchemy parameters.
  - The lock SQL uses a bind parameter for the id. The `f"..."` strings contain only constants (`_KEY`, the timeout).
  - Order lookup filters by tenant and customer.
- Authorization:
  - Both approvals routes use `require_role(ADMIN)`, and the global CSRF dependency covers the POST.
  - A demo admin with scope `none` gets 404, and one with scope `customer` gets 404 for another customer's approval.
  - A real admin from another tenant gets the same 404 as a missing id.
  - The conversation id comes from the approval row and goes through `load_owned_conversation`. `DecisionIn` ignores extra fields.
- Session token:
  - `demo_customer_id` is a signed claim, not request input.
  - The scope is re-checked against a live demo customer on every request.
  - The token expiry is the minimum of the admin's and the customer's expiry.
  - `REQUIRED_CLAIMS` keeps `exp` mandatory.
- AI-specific:
  - The model never supplies `tenant_id` or `customer_id`. `run_tool` strips them, and `CustomerScope` is built from checkpointed state.
  - There is no model-facing refund tool. Eligibility and amount are plain code.
  - The refund outcome message is a fixed template.
  - A model that picks the wrong intent cannot execute anything.
  - A tool round is capped at 3 calls, and a turn at `chat_max_llm_calls_per_turn`.
- Data exposure:
  - Not-found text is the same for a missing, foreign or other-tenant order.
  - Logs carry exception class names, not conversation text.
  - The lock engine hides parameters and logs only the class name on a bad URL.
- Frontend: the customer's refund reason, item names and rule details are rendered as React text. `renderBold` builds only `<strong>` elements.
- Secrets and config: `CHECKPOINT_DATABASE_URL` is in `.env.example` and `deploy/app.env.example`, and tests check this. No keys are committed.
- Dependencies: no new package was visible in the diff (the `pyproject.toml` and `uv.lock` changes are not in it). If `langgraph`, `langgraph-checkpoint-postgres` and `psycopg-pool` were added, check them for cp313 wheels and known advisories.

### Tests read for the security criteria
The tests I read prove what they claim.
- `test_admin_scope.py`:
  - covers scope kinds, expiry, a ghost customer, a real admin ignoring the claim, two-browser separation, and `back-to-customer` (403 without a claim, 401 for an expired customer).
- `test_approvals_api.py`:
  - covers customer role (403), missing CSRF (403), other-tenant admin (404, with checkpoint rows and counts unchanged), demo admin versus another visitor (404), and body ids ignored.
  - covers a retry after a failed resume (once only), a repeat that does not take the lock, concurrent identical decisions, and a script-tag reason stored as text.
- Gap (suggestion): I found no test for two opposite decisions racing (approve and reject at once). The code is correct, because `WHERE status='pending'` lets one UPDATE win and the loser gets `AlreadyDecided`. A test would pin it.

### Done well
- The decision is saved first, in its own transaction. The graph resumes second and reads the decision from the row, so a spoofed or duplicate resume signal cannot change the outcome. `execute_mock_refund` re-reads the approval under RLS and refuses anything unapproved.
- The database enforces the invariants as well as the code. Examples are one open refund per order (partial unique index), `CHECK (mock)`, composite tenant foreign keys, and a constraint that ties `decided_by` to the decision status.
- The demo admin's scope is derived from a signed claim and re-verified against a live demo customer on each request. The token cannot outlive the customer, and a missing scope means an empty queue rather than the whole tenant.
- `run_tool` strips injected identity keys, gives the same text for every kind of "not found", and logs only the exception class.
