import { QueryClient } from '@tanstack/react-query'

import { ApiError } from '@/api/client'

/** One per app. Retries lost connections, but not an answer from the API: it won't change. */
export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: (failures, error) => !(error instanceof ApiError) && failures < 2 },
    },
  })
}
