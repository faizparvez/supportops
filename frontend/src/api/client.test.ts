import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiError, stubApi } from '@/test/api'

import { adminLoginErrorMessage, uploadErrorMessage } from '@/lib/errors'

import { adminLogin, logout, tryAsAdmin, tryAsCustomer } from './auth'
import { ApiError, apiGet, apiPost, csrfToken, RateLimitError, UnauthorizedError } from './client'
import { fetchDocuments, uploadDocument } from './documents'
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

describe('csrfToken', () => {
  it('fetches a new token from /auth/csrf each time', async () => {
    let issued = 0
    const calls = stubApi({
      'GET /auth/csrf': () => Response.json({ csrf_token: `token-${++issued}` }),
    })

    expect(await csrfToken()).toBe('token-1')
    expect(await csrfToken()).toBe('token-2')
    expect(calls).toEqual(['GET /auth/csrf', 'GET /auth/csrf'])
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
    const admin = {
      role: 'admin',
      tenant_name: 'Veloura',
      is_demo: true,
      expires_at: null,
      can_upload: false,
    }
    stubApi({ 'POST /demo/admin': () => Response.json(admin) })

    expect(await tryAsAdmin()).toEqual(admin)
  })
})

describe('apiPost bodies', () => {
  function postInit(): RequestInit | undefined {
    return vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'POST')?.[1]
  }

  it('sends JSON with its content type and the CSRF token', async () => {
    stubApi({ 'POST /auth/login': () => Response.json({}) })

    await apiPost('/auth/login', { json: { tenant: 'veloura' } })

    const headers = new Headers(postInit()?.headers)
    expect(headers.get('Content-Type')).toBe('application/json')
    expect(headers.get('X-CSRF-Token')).toBe('token')
    expect(postInit()?.body).toBe('{"tenant":"veloura"}')
  })

  it('sends FormData as is, so the browser sets the multipart boundary', async () => {
    stubApi({ 'POST /documents': () => Response.json({}, { status: 202 }) })
    const form = new FormData()
    form.append('file', new File(['# hi'], 'a.md'))

    await apiPost('/documents', { form })

    const headers = new Headers(postInit()?.headers)
    expect(headers.get('Content-Type')).toBeNull()
    expect(headers.get('X-CSRF-Token')).toBe('token')
    expect(postInit()?.body).toBe(form)
  })
})

describe('documents and admin sign-in calls', () => {
  it('lists documents', async () => {
    stubApi({ 'GET /documents': () => Response.json([]) })

    expect(await fetchDocuments()).toEqual([])
  })

  it('uploads the file in a form field named "file"', async () => {
    const queued = { id: 'd1', title: 'faq.md', status: 'queued' }
    stubApi({ 'POST /documents': () => Response.json(queued, { status: 202 }) })
    const file = new File(['# FAQ'], 'faq.md')

    expect(await uploadDocument(file)).toEqual(queued)
    const body = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'POST')?.[1]?.body
    expect((body as FormData).get('file')).toBe(file)
  })

  it('signs an admin in with tenant, email and password', async () => {
    const admin = {
      role: 'admin',
      tenant_name: 'Veloura',
      is_demo: false,
      expires_at: null,
      can_upload: true,
    }
    stubApi({ 'POST /auth/login': () => Response.json(admin) })

    expect(await adminLogin({ tenant: 'veloura', email: 'a@b.example', password: 'pw' })).toEqual(
      admin,
    )
  })
})

describe('error messages', () => {
  it.each([
    [403, "You don't have permission to upload documents."],
    [413, 'This file is too large.'],
    [415, 'Only Markdown (.md, .markdown) and PDF files are supported.'],
    [422, 'This file is empty.'],
    [500, 'Something went wrong. Please try again.'],
  ])('upload %i reads "%s"', (status, message) => {
    expect(uploadErrorMessage(new ApiError(status))).toBe(message)
  })

  it('admin sign-in failures never say which field was wrong', () => {
    expect(adminLoginErrorMessage(new UnauthorizedError())).toBe(
      'Sign-in failed. Check your details and try again.',
    )
    expect(adminLoginErrorMessage(new ApiError(503))).toBe('Something went wrong. Please try again.')
  })
})
