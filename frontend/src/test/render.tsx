import { type QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'

import App from '@/App'
import { createQueryClient } from '@/lib/queryClient'

/** Render the whole app at a URL. Returns its query cache, to check what is kept and cleared. */
export function renderApp(url: string, state?: unknown): QueryClient {
  const client = createQueryClient()
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[{ pathname: url, state }]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return client
}
