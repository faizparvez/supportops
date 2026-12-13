import { useQuery } from '@tanstack/react-query'

import { fetchHealth } from '@/api/health'
import { Button } from '@/components/ui/button'

const DB_LABEL = {
  ok: 'connected',
  error: 'unreachable',
  not_configured: 'not configured',
} as const

/** M0a placeholder page: proves the SPA can reach the API. Replaced by login in M1. */
export default function App() {
  const health = useQuery({ queryKey: ['health'], queryFn: fetchHealth, retry: false })

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 p-6">
      <h1 className="text-2xl font-semibold">SupportOps</h1>

      <section aria-label="API status" className="rounded-lg border p-4 text-sm">
        {health.isPending && <p>Checking API…</p>}
        {health.isError && <p className="text-destructive">API unreachable: {health.error.message}</p>}
        {health.isSuccess && (
          <dl className="grid grid-cols-2 gap-1">
            <dt className="text-muted-foreground">API</dt>
            <dd>{health.data.status}</dd>
            <dt className="text-muted-foreground">Database</dt>
            <dd>{DB_LABEL[health.data.db]}</dd>
          </dl>
        )}
      </section>

      <Button variant="outline" onClick={() => void health.refetch()} disabled={health.isFetching}>
        Check again
      </Button>
    </main>
  )
}
