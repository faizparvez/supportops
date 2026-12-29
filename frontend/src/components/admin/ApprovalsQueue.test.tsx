import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { Approval } from '@/api/approvals'
import { apiError, stubApi } from '@/test/api'

import { ApprovalsQueue } from './ApprovalsQueue'

const DECIDE = 'POST /admin/approvals/a1/decision'

const RULES = [
  { rule: 1, name: 'Delivered', passed: true, detail: 'Delivered on 2026-12-01' },
  { rule: 2, name: 'Within 30 days', passed: true, detail: '12 days ago' },
  { rule: 3, name: 'Not final sale', passed: true, detail: 'No final-sale items' },
  { rule: 4, name: 'Order belongs to customer', passed: true, detail: 'Yes' },
  { rule: 5, name: 'No other refund', passed: true, detail: 'None open' },
]

function approval(overrides: Partial<Approval> = {}): Approval {
  return {
    id: 'a1',
    status: 'pending',
    created_at: '2026-12-20T10:00:00Z',
    decided_at: null,
    decision_reason: null,
    needs_retry: false,
    order_number: 'VO-10023',
    currency: 'USD',
    amount_cents: 12900,
    refund_reason: 'wrong size',
    refund_status: 'requested',
    items: [
      { sku: 'CS-1', name: 'Courtside sneaker', size: '42', qty: 1, price_cents: 12900, final_sale: false },
    ],
    policy_result: { eligible: true, amount_cents: 12900, excluded_items: [], rules: RULES },
    ...overrides,
  }
}

const RESULT = { approval_id: 'a1', status: 'approved', refund_status: 'executed', completed: true }

function renderQueue() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ApprovalsQueue />
    </QueryClientProvider>,
  )
}

function decisionBody(): unknown {
  const call = vi.mocked(fetch).mock.calls.find(([url]) => url === '/admin/approvals/a1/decision')
  return JSON.parse(String(call?.[1]?.body))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ApprovalsQueue', () => {
  it('shows the order, items, amount, the five rules and the reason', async () => {
    stubApi({ 'GET /admin/approvals': () => Response.json([approval()]) })
    renderQueue()

    const row = await screen.findByRole('article', { name: 'Refund for order VO-10023' })
    expect(within(row).getByText(/Courtside sneaker/)).toBeInTheDocument()
    expect(within(row).getByText('$129.00')).toBeInTheDocument()
    expect(within(within(row).getByLabelText('Policy checks')).getAllByRole('listitem')).toHaveLength(5)
    expect(within(row).getByText(/Within 30 days/)).toBeInTheDocument()
    expect(within(row).getByText('wrong size')).toBeInTheDocument()
  })

  it('says when the queue is empty', async () => {
    stubApi({ 'GET /admin/approvals': () => Response.json([]) })
    renderQueue()

    expect(await screen.findByText('No refunds are waiting for review.')).toBeInTheDocument()
  })

  it('needs a reason before it approves or rejects', async () => {
    stubApi({ 'GET /admin/approvals': () => Response.json([approval()]) })
    renderQueue()

    expect(await screen.findByRole('button', { name: 'Approve' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled()
    expect(screen.getByLabelText('Reason')).toHaveAttribute('maxlength', '500')
  })

  it.each([
    ['Approve', 'approve'],
    ['Reject', 'reject'],
  ])('%s calls decide with the CSRF token and the reason', async (button, decision) => {
    stubApi({
      'GET /admin/approvals': () => Response.json([approval()]),
      [DECIDE]: () => Response.json(RESULT),
    })
    renderQueue()

    fireEvent.change(await screen.findByLabelText('Reason'), { target: { value: 'checked it' } })
    fireEvent.click(screen.getByRole('button', { name: button }))

    await waitFor(() => expect(decisionBody()).toEqual({ decision, reason: 'checked it' }))
    const call = vi.mocked(fetch).mock.calls.find(([url]) => url === '/admin/approvals/a1/decision')
    expect(new Headers(call?.[1]?.headers).get('X-CSRF-Token')).toBe('token')
  })

  it('refreshes the activity log after a decision succeeds, not after one fails', async () => {
    let fail = true
    stubApi({
      'GET /admin/approvals': () => Response.json([approval()]),
      [DECIDE]: () => (fail ? apiError(503) : Response.json(RESULT)),
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    render(
      <QueryClientProvider client={client}>
        <ApprovalsQueue />
      </QueryClientProvider>,
    )
    const activityCalls = () =>
      invalidate.mock.calls.filter(([filters]) => filters?.queryKey?.[0] === 'activity')

    fireEvent.change(await screen.findByLabelText('Reason'), { target: { value: 'checked it' } })
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ['approvals'] }))
    expect(activityCalls()).toHaveLength(0)

    fail = false
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(activityCalls()).toHaveLength(1))
  })

  it('shows a needs_retry row with Retry, which repeats the saved decision', async () => {
    stubApi({
      'GET /admin/approvals': () =>
        Response.json([
          approval({ status: 'approved', needs_retry: true, decision_reason: 'fine by me' }),
        ]),
      [DECIDE]: () => Response.json(RESULT),
    })
    renderQueue()

    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))

    await waitFor(() => expect(decisionBody()).toEqual({ decision: 'approve', reason: 'fine by me' }))
  })

  it('says "resume in progress, retry" on a 409 resume_in_progress', async () => {
    stubApi({
      'GET /admin/approvals': () => Response.json([approval()]),
      [DECIDE]: () => Response.json({ detail: 'resume_in_progress' }, { status: 409 }),
    })
    renderQueue()

    fireEvent.change(await screen.findByLabelText('Reason'), { target: { value: 'ok' } })
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Resume in progress, retry.')
  })

  it('says "saved, retry" on a 503', async () => {
    stubApi({
      'GET /admin/approvals': () => Response.json([approval()]),
      [DECIDE]: () => Response.json({ detail: 'resume_failed' }, { status: 503 }),
    })
    renderQueue()

    fireEvent.change(await screen.findByLabelText('Reason'), { target: { value: 'ok' } })
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Decision saved, retry to finish.')
  })

  it('shows a reason with <script> as text (AC37)', async () => {
    const hostile = '<script>alert(1)</script>'
    stubApi({
      'GET /admin/approvals': () =>
        Response.json([approval({ refund_reason: hostile, decision_reason: hostile })]),
    })
    renderQueue()

    expect(await screen.findByText(hostile)).toBeInTheDocument()
    expect(document.querySelector('script')).toBeNull()
  })
})
