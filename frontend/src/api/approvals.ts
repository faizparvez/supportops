/** The admin's approvals queue. Mirrors backend/src/supportops/api/approvals.py. */

import { ApiError, apiGet, csrfToken, UnauthorizedError } from './client'

export interface ApprovalItem {
  sku: string
  name: string
  size: string | null
  qty: number
  price_cents: number
  final_sale: boolean
}

export interface Approval {
  id: string
  status: string
  created_at: string
  decided_at: string | null
  decision_reason: string | null
  /** Decided, but the customer hasn't been told yet: show Retry. */
  needs_retry: boolean
  order_number: string
  currency: string
  amount_cents: number
  refund_reason: string
  refund_status: string
  items: ApprovalItem[]
  policy_result: Record<string, unknown>
}

export type DecisionKind = 'approve' | 'reject'

export interface DecisionResult {
  approval_id: string
  status: string
  refund_status: string
  completed: boolean
}

export const fetchApprovals = () => apiGet<Approval[]>('/admin/approvals')

const MESSAGES: Record<string, string> = {
  resume_in_progress: 'Resume in progress, retry.',
  resume_failed: 'Decision saved, retry to finish.',
  already_decided: 'This refund was already decided the other way.',
}

/** A refused decision. `message` says what to do; `code` is the server's `detail`. */
export class DecisionError extends ApiError {
  readonly code: string

  constructor(status: number, code: string) {
    super(status)
    this.code = code
    this.message = MESSAGES[code] ?? 'Something went wrong. Please try again.'
  }
}

/**
 * Approve or reject. Only the decision and a reason are sent: the server takes the tenant,
 * the admin and the conversation from the session and the approval row (AC17).
 */
export async function decide(
  approvalId: string,
  decision: DecisionKind,
  reason: string,
): Promise<DecisionResult> {
  const response = await fetch(`/admin/approvals/${encodeURIComponent(approvalId)}/decision`, {
    method: 'POST',
    headers: { 'X-CSRF-Token': await csrfToken(), 'Content-Type': 'application/json' },
    body: JSON.stringify({ decision, reason }),
  })
  if (response.status === 401) throw new UnauthorizedError()
  if (!response.ok) {
    let detail: unknown
    try {
      detail = ((await response.json()) as { detail?: unknown }).detail
    } catch {
      detail = undefined
    }
    throw new DecisionError(response.status, typeof detail === 'string' ? detail : '')
  }
  return (await response.json()) as DecisionResult
}
