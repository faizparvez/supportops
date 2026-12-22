import { type QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { StrictMode } from 'react'
import { MemoryRouter } from 'react-router'

import App from '@/App'
import { createQueryClient } from '@/lib/queryClient'

/**
 * Render the whole app at a URL. Returns its query cache, to check what is kept and cleared.
 * `strict` wraps it in StrictMode, which runs every effect twice in development, as `npm run dev`
 * does in the browser.
 */
export function renderApp(url: string, state?: unknown, { strict = false } = {}): QueryClient {
  const client = createQueryClient()
  const app = (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[{ pathname: url, state }]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>
  )
  render(strict ? <StrictMode>{app}</StrictMode> : app)
  return client
}
