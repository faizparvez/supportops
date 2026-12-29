import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, CircleCheck, CircleX, X } from 'lucide-react'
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
import { cn } from 'cn'
import { errorMessage } from '@/lib/errors'

/** The server's limit on a decision reason (api/approvals.py DecisionIn). */
const MAX_REASON_CHARS = 500

/** "order_delivered" as "Order delivered". Display only; the stored name is unchanged. */
const readableRule = (name: string) => {
  const spaced = name.replace(/_/g, ' ').trim()
  return spaced.charAt(0).toUpperCase() + spaced.slice(1)
}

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
    return (
      <p className="flex items-center gap-2 rounded-xl border border-dashed border-deep/25 bg-white p-4 text-sm text-muted-foreground">
        <CircleCheck aria-hidden="true" className="size-4 text-success" />
        No refunds are waiting for review.
      </p>
    )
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
    // A completed decision wrote tool calls (the mock refund): show them without a reload.
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['activity'] }),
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
      className="flex flex-col gap-3 rounded-xl border border-deep/15 bg-white p-4 text-sm shadow-sm"
    >
      <header className="flex items-baseline justify-between gap-4">
        <h3 className="font-semibold">Order {approval.order_number}</h3>
        <p className="text-xl font-semibold tabular-nums">
          {formatMoney(approval.amount_cents, approval.currency)}
        </p>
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
      <p className="rounded-lg bg-muted p-3 break-words">
        <span className="block text-xs font-medium text-muted-foreground">Customer's reason: </span>
        <span>{approval.refund_reason}</span>
      </p>
      <section aria-label="Policy checks">
        <ol className="flex flex-col gap-1.5">
          {rulesOf(approval).map((rule) => (
            <li
              key={rule.rule}
              className={cn(
                'flex items-start gap-2 rounded-md px-2 py-1.5',
                !rule.passed && 'bg-danger-soft',
              )}
            >
              {rule.passed ? (
                <Check aria-label="Passed" className="mt-0.5 size-4 shrink-0 text-success" />
              ) : (
                <X aria-label="Failed" className="mt-0.5 size-4 shrink-0 text-danger" />
              )}
              <span className="min-w-0 break-words">
                <span className="font-medium">{readableRule(rule.name)}:</span>{' '}
                <span className="text-foreground/80">{rule.detail}</span>
              </span>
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
              className="rounded-md border border-input bg-card px-3 py-2 outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/30"
              value={reason}
              maxLength={MAX_REASON_CHARS}
              rows={2}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          {!trimmed && (
            <p className="text-xs text-muted-foreground">Add a reason to approve or reject.</p>
          )}
          <div className="flex gap-2">
            <Button
              type="submit"
              size="lg"
              className="flex-1 bg-success text-success-foreground hover:bg-success/85 sm:flex-none"
              disabled={busy || !trimmed}
            >
              <Check aria-hidden="true" data-icon="inline-start" />
              Approve
            </Button>
            <Button
              type="button"
              size="lg"
              variant="outline"
              className="flex-1 border-danger/50 text-danger hover:bg-danger-soft hover:text-danger sm:flex-none"
              disabled={busy || !trimmed}
              onClick={() => mutation.mutate({ decision: 'reject', reason: trimmed })}
            >
              <CircleX aria-hidden="true" data-icon="inline-start" />
              Reject
            </Button>
          </div>
        </form>
      )}
      {mutation.isError && (
        <p role="alert" className="text-danger">
          {mutation.error instanceof DecisionError
            ? mutation.error.message
            : errorMessage(mutation.error)}
        </p>
      )}
    </article>
  )
}
