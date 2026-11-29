/** Typed client for GET /health. Mirrors backend/src/supportops/api/health.py. */

export type DbStatus = 'ok' | 'error' | 'not_configured'

export interface Health {
  status: 'ok'
  db: DbStatus
}

export const API_URL: string = import.meta.env.VITE_API_URL ?? 'http://localhost:8000'

/** Fetch API health; throws on non-2xx so TanStack Query reports it as an error state. */
export async function fetchHealth(): Promise<Health> {
  const response = await fetch(`${API_URL}/health`)
  if (!response.ok) {
    throw new Error(`API returned ${response.status}`)
  }
  return (await response.json()) as Health
}
