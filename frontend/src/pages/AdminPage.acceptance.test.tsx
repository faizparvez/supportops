// Acceptance tests for spec 02 (M1), for what AdminPage.test.tsx leaves open.
// AC26: 'returns to login when the admin session has expired', 'shows a readable message ...'
import { screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiError, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AdminPage (acceptance)', () => {
  // AC26
  it('returns to login when the admin session has expired', async () => {
    stubApi({ 'GET /auth/me': () => apiError(401) })
    renderApp('/app/admin')

    expect(await screen.findByRole('button', { name: 'Try as admin' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Your session has expired')
  })

  // AC26 (R35: a readable message for other errors; a server error is not an expired session)
  it('shows a readable message when the session check fails', async () => {
    stubApi({ 'GET /auth/me': () => apiError(500) })
    renderApp('/app/admin')

    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')
    expect(screen.queryByRole('button', { name: 'Try as admin' })).not.toBeInTheDocument()
  })
})
