import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiError, stubApi } from '@/test/api'

import { decide, DecisionError, fetchApprovals } from './approvals'

afterEach(() => {
  vi.unstubAllGlobals()
})

const RESULT = { approval_id: 'a1', status: 'approved', refund_status: 'executed', completed: true }

function failure(status: number, detail: string): Response {
  return Response.json({ detail }, { status })
}

describe('fetchApprovals', () => {
  it('returns the queue', async () => {
    stubApi({ 'GET /admin/approvals': () => Response.json([]) })

    expect(await fetchApprovals()).toEqual([])
  })
})

describe('decide', () => {
  it('sends the CSRF token and only the decision and reason', async () => {
    stubApi({ 'POST /admin/approvals/a1/decision': () => Response.json(RESULT) })

    const result = await decide('a1', 'approve', 'looks fine')

    expect(result).toEqual(RESULT)
    const post = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'POST')
    const init = post?.[1] as RequestInit
    expect((init.headers as Record<string, string>)['X-CSRF-Token']).toBe('token')
    expect(JSON.parse(init.body as string)).toEqual({ decision: 'approve', reason: 'looks fine' })
  })

  it('maps 409 resume_in_progress to a retry message', async () => {
    stubApi({ 'POST /admin/approvals/a1/decision': () => failure(409, 'resume_in_progress') })

    const error = await decide('a1', 'approve', 'ok').catch((e: unknown) => e)

    expect(error).toBeInstanceOf(DecisionError)
    expect((error as DecisionError).message).toBe('Resume in progress, retry.')
  })

  it('maps 503 resume_failed to "saved, retry"', async () => {
    stubApi({ 'POST /admin/approvals/a1/decision': () => failure(503, 'resume_failed') })

    const error = await decide('a1', 'reject', 'no').catch((e: unknown) => e)

    expect((error as DecisionError).message).toBe('Decision saved, retry to finish.')
  })

  it('maps 409 already_decided to its own message', async () => {
    stubApi({ 'POST /admin/approvals/a1/decision': () => failure(409, 'already_decided') })

    const error = await decide('a1', 'reject', 'no').catch((e: unknown) => e)

    expect((error as DecisionError).code).toBe('already_decided')
  })

  it('keeps other failures as a DecisionError with the status', async () => {
    stubApi({ 'POST /admin/approvals/a1/decision': () => apiError(404) })

    const error = await decide('a1', 'approve', 'ok').catch((e: unknown) => e)

    expect((error as DecisionError).status).toBe(404)
  })
})
