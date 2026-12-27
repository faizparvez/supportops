import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'

import {
  type Approval,
  decide,
  type DecisionKind,
  DecisionError,
  fetchApprovals,
} from '@/api/approvals'
import { UnauthorizedError } from '@/api/client'
import { SessionExpired } from '@/components/SessionExpired'
import { ErrorNotice } from '@/components/SignedInPage'
import { Button } from '@/components/ui/button'
import { errorMessage } from '@/lib/errors'

/** The server's limit on a decision reason (api/approvals.py DecisionIn). */
const MAX_REASON_CHARS = 500

const formatMoney = (cents: number, currency: string) =>
  new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(cents / 100)

interface Rule {
  rule: number
  name: string
  passed: boolean
  detail: string
}

/** The five rule results the policy stored with the approval. */
function rulesOf(approval: Approval): Rule[] {
  const rules = approval.policy_result.rules
  return Array.isArray(rules) ? (rules as Rule[]) : []
}

/**
 * Refunds waiting for an admin, or decided but not yet told to the customer. Everything from
 * the customer or the policy (reason, item names, rule details) is rendered as text, never HTML.
 */
export function ApprovalsQueue() {
  const approvals = useQuery({ queryKey: ['approvals'], queryFn: fetchApprovals })

  if (approvals.error instanceof UnauthorizedError) return <SessionExpired />
  if (approvals.isError) return <ErrorNotice error={approvals.error} />
  if (approvals.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>
  if (approvals.data.length === 0) {
    return <p className="text-sm">No refunds are waiting for review.</p>
  }
  return (
    <div className="flex flex-col gap-3">
      {approvals.data.map((approval) => (
        <ApprovalRow key={approval.id} approval={approval} />
      ))}
    </div>
  )
}

function ApprovalRow({ approval }: { approval: Approval }) {
  const queryClient = useQueryClient()
  const [reason, setReason] = useState('')
  const mutation = useMutation({
    mutationFn: (vars: { decision: DecisionKind; reason: string }) =>
      decide(approval.id, vars.decision, vars.reason),
    // A refetch shows the row gone (completed) or in its needs_retry state.
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['approvals'] }),
  })

  const trimmed = reason.trim()
  const busy = mutation.isPending

  function submit(decision: DecisionKind) {
    return (event: FormEvent) => {
      event.preventDefault()
      if (trimmed) mutation.mutate({ decision, reason: trimmed })
    }
  }

  // A decided row repeats what is already saved: the server keeps the first decision.
  const savedDecision: DecisionKind = approval.status === 'approved' ? 'approve' : 'reject'

  return (
    <article
      aria-label={`Refund for order ${approval.order_number}`}
      className="flex flex-col gap-3 rounded-lg border p-4 text-sm"
    >
      <header className="flex items-baseline justify-between gap-4">
        <h3 className="font-semibold">Order {approval.order_number}</h3>
        <p className="font-medium">{formatMoney(approval.amount_cents, approval.currency)}</p>
      </header>
      <ul className="text-muted-foreground">
        {approval.items.map((item) => (
          <li key={item.sku}>
            {item.qty} × {item.name}
            {item.size ? ` (${item.size})` : ''}
            {item.final_sale ? ' — final sale' : ''}
          </li>
        ))}
      </ul>
      <p>
        <span className="text-muted-foreground">Customer's reason: </span>
        <span>{approval.refund_reason}</span>
      </p>
      <section aria-label="Policy checks">
        <ol className="flex flex-col gap-1">
          {rulesOf(approval).map((rule) => (
            <li key={rule.rule}>
              <span aria-label={rule.passed ? 'Passed' : 'Failed'}>{rule.passed ? '✓' : '✗'}</span>{' '}
              {rule.name}: <span className="text-muted-foreground">{rule.detail}</span>
            </li>
          ))}
        </ol>
      </section>

      {approval.needs_retry ? (
        <div className="flex flex-col gap-2">
          <p>
            Decided: {approval.status}
            {approval.decision_reason && (
              <>
                {' '}
                — <span>{approval.decision_reason}</span>
              </>
            )}
            . The customer has not been told yet.
          </p>
          <div>
            <Button
              variant="outline"
              disabled={busy}
              onClick={() =>
                mutation.mutate({
                  decision: savedDecision,
                  reason: approval.decision_reason ?? 'retry',
                })
              }
            >
              Retry
            </Button>
          </div>
        </div>
      ) : (
        <form className="flex flex-col gap-2" onSubmit={submit('approve')}>
          <label className="flex flex-col gap-1">
            Reason
            <textarea
              className="rounded-md border bg-background px-3 py-2"
              value={reason}
              maxLength={MAX_REASON_CHARS}
              rows={2}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !trimmed}>
              Approve
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={busy || !trimmed}
              onClick={() => mutation.mutate({ decision: 'reject', reason: trimmed })}
            >
              Reject
            </Button>
          </div>
        </form>
      )}
      {mutation.isError && (
        <p role="alert" className="text-destructive">
          {mutation.error instanceof DecisionError
            ? mutation.error.message
            : errorMessage(mutation.error)}
        </p>
      )}
    </article>
  )
}
