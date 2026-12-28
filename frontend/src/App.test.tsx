import { screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

afterEach(() => {
  vi.unstubAllGlobals()
})

it.each(['/', '/no-such-page'])('sends %s to the login page', async (url) => {
  stubApi({})

  renderApp(url)

  expect(await screen.findByRole('button', { name: 'Try as customer' })).toBeInTheDocument()
})

it.each(['/app', '/app/'])('shows the landing page at %s, before login', async (url) => {
  stubApi({})

  renderApp(url)

  expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent(/handles your customer support/)
  expect(screen.queryByRole('button', { name: 'Try as customer' })).not.toBeInTheDocument()
})
