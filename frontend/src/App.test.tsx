import { screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

afterEach(() => {
  vi.unstubAllGlobals()
})

it.each(['/', '/app', '/no-such-page'])('sends %s to the login page', async (url) => {
  stubApi({})

  renderApp(url)

  expect(await screen.findByRole('button', { name: 'Try as customer' })).toBeInTheDocument()
})
