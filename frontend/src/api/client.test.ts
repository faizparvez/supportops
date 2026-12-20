import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiError, stubApi } from '@/test/api'

import { logout, tryAsAdmin, tryAsCustomer } from './auth'
import { ApiError, apiGet, apiPost, RateLimitError, UnauthorizedError } from './client'
import { fetchOrders } from './orders'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('apiGet', () => {
  it('returns the JSON body', async () => {
    stubApi({ 'GET /orders': () => Response.json([]) })

    expect(await fetchOrders()).toEqual([])
  })

  it('turns 401 into UnauthorizedError', async () => {
    stubApi({ 'GET /orders': () => apiError(401) })

    await expect(apiGet('/orders')).rejects.toBeInstanceOf(UnauthorizedError)
  })

  it('turns any other failure into ApiError with its status', async () => {
    stubApi({ 'GET /orders': () => apiError(503) })

    const error = await apiGet('/orders').catch((e: unknown) => e)
    expect(error).toBeInstanceOf(ApiError)
    expect(error).toMatchObject({ status: 503 })
  })
})

describe('apiPost', () => {
  it('fetches a new CSRF token for every request and sends it in the header', async () => {
    let issued = 0
    const calls = stubApi({
      'GET /auth/csrf': () => Response.json({ csrf_token: `token-${++issued}` }),
      'POST /demo/admin': () => Response.json({}),
    })

    await apiPost('/demo/admin')
    await apiPost('/demo/admin')

    expect(calls).toEqual([
      'GET /auth/csrf',
      'POST /demo/admin',
      'GET /auth/csrf',
      'POST /demo/admin',
    ])
    const sent = vi
      .mocked(fetch)
      .mock.calls.filter(([, init]) => init?.method === 'POST')
      .map(([, init]) => new Headers(init?.headers).get('X-CSRF-Token'))
    expect(sent).toEqual(['token-1', 'token-2'])
  })

  it('reads the wait from Retry-After on 429', async () => {
    stubApi({ 'POST /demo/customer': () => apiError(429, { 'Retry-After': '90' }) })

    const error = await tryAsCustomer().catch((e: unknown) => e)
    expect(error).toBeInstanceOf(RateLimitError)
    expect(error).toMatchObject({ status: 429, retryAfterSeconds: 90 })
  })

  it('falls back to a minute when Retry-After is missing', async () => {
    stubApi({ 'POST /demo/customer': () => apiError(429) })

    await expect(tryAsCustomer()).rejects.toMatchObject({ retryAfterSeconds: 60 })
  })

  it('accepts an empty 204 answer', async () => {
    stubApi({ 'POST /auth/logout': () => new Response(null, { status: 204 }) })

    await expect(logout()).resolves.toBeUndefined()
  })

  it('returns who is signed in', async () => {
    const admin = { role: 'admin', tenant_name: 'Veloura', is_demo: true, expires_at: null }
    stubApi({ 'POST /demo/admin': () => Response.json(admin) })

    expect(await tryAsAdmin()).toEqual(admin)
  })
})
