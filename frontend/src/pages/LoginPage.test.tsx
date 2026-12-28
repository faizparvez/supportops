import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiError, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('LoginPage', () => {
  it.each([
    ['Try as customer', 'POST /demo/customer'],
    ['Try as admin', 'POST /demo/admin'],
  ])('"%s" calls %s', async (button, call) => {
    const calls = stubApi({ [call]: () => apiError(503) })
    renderApp('/app/login')

    click(button)

    await screen.findByRole('alert')
    expect(calls).toEqual(['GET /auth/csrf', call])
  })

  it.each([
    ['1', 'Try again in 1 minute.'],
    ['61', 'Try again in 2 minutes.'],
    ['3600', 'Try again in 60 minutes.'],
  ])('explains the demo limit (Retry-After: %s)', async (seconds, wait) => {
    stubApi({ 'POST /demo/customer': () => apiError(429, { 'Retry-After': seconds }) })
    renderApp('/app/login')

    click('Try as customer')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      `Too many demo sessions from your network. ${wait}`,
    )
  })

  it.each([
    ['a server error', () => apiError(503)],
    ['no connection', () => Promise.reject(new TypeError('Failed to fetch'))],
  ])('shows a readable message for %s', async (_case, answer) => {
    stubApi({ 'POST /demo/admin': answer })
    renderApp('/app/login')

    click('Try as admin')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Something went wrong. Please try again.',
    )
  })

  it('disables both buttons while signing in, so a double click makes one account', async () => {
    stubApi({ 'POST /demo/customer': () => new Promise<Response>(() => {}) })
    renderApp('/app/login')

    click('Try as customer')

    await waitFor(() => {
      for (const button of screen.getAllByRole('button')) expect(button).toBeDisabled()
    })
  })

  it('says so when the session has expired', () => {
    stubApi({})
    renderApp('/app/login', { expired: true })

    expect(screen.getByRole('status')).toHaveTextContent('Your session has expired')
  })

  it('says nothing about expiry on a first visit', () => {
    stubApi({})
    renderApp('/app/login')

    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})

describe('LoginPage admin sign-in', () => {
  const UPLOAD_ADMIN = {
    role: 'admin',
    tenant_name: 'Veloura Outfitters',
    is_demo: false,
    expires_at: null,
    can_upload: true,
    can_return_to_customer: false,
  }

  function fillIn(tenant: string, email: string, password: string) {
    fireEvent.click(screen.getByRole('button', { name: 'Staff sign-in' }))
    const form = screen.getByRole('form', { name: 'Admin sign-in' })
    fireEvent.change(within(form).getByLabelText('Company'), { target: { value: tenant } })
    fireEvent.change(within(form).getByLabelText('Email'), { target: { value: email } })
    fireEvent.change(within(form).getByLabelText('Password'), { target: { value: password } })
    fireEvent.click(within(form).getByRole('button', { name: 'Sign in' }))
  }

  it('signs in with POST /auth/login and opens the admin pages', async () => {
    stubApi({
      'POST /auth/login': () => Response.json(UPLOAD_ADMIN),
      'GET /auth/me': () => Response.json(UPLOAD_ADMIN),
      'GET /documents': () => Response.json([]),
    })
    renderApp('/app/login')

    fillIn('veloura', 'admin@veloura.example', 'a-long-password')

    expect(await screen.findByRole('heading', { name: 'Admin' })).toBeInTheDocument()
    const post = vi.mocked(fetch).mock.calls.find(([url]) => url === '/auth/login')?.[1]
    expect(JSON.parse(post?.body as string)).toEqual({
      tenant: 'veloura',
      email: 'admin@veloura.example',
      password: 'a-long-password',
    })
    expect(new Headers(post?.headers).get('X-CSRF-Token')).toBe('token')
  })

  it('says only that sign-in failed, never which field was wrong', async () => {
    stubApi({ 'POST /auth/login': () => apiError(401) })
    renderApp('/app/login')

    fillIn('veloura', 'nobody@veloura.example', 'wrong')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Sign-in failed. Check your details and try again.')
    expect(alert.textContent).not.toMatch(/email|password|company|tenant/i)
    expect(screen.getByRole('button', { name: 'Try as admin' })).toBeInTheDocument()
  })

  it.each([
    ['900', '15 minutes'],
    ['45', '1 minute'],
  ])('says how long to wait after too many attempts (Retry-After %s)', async (seconds, wait) => {
    stubApi({ 'POST /auth/login': () => apiError(429, { 'Retry-After': seconds }) })
    renderApp('/app/login')

    fillIn('veloura', 'admin@veloura.example', 'wrong')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      `Too many sign-in attempts. Try again in ${wait}.`,
    )
  })
})
