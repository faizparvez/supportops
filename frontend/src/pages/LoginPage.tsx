import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useLocation, useNavigate } from 'react-router'

import { tryAsAdmin, tryAsCustomer } from '@/api/auth'
import { Button } from '@/components/ui/button'
import { errorMessage } from '@/lib/errors'

/** One-click demo login. There is no password form: that login is API only (R44). */
export default function LoginPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const expired = (useLocation().state as { expired?: boolean } | null)?.expired === true

  // Logout and an expired session both end here, so this is where the old session's data goes.
  // Not on the page being left: its queries are still in use and would refetch at once.
  useEffect(() => queryClient.clear(), [queryClient])

  const login = useMutation({
    mutationFn: (signIn: typeof tryAsCustomer) => signIn(),
    onSuccess: (user) => {
      // Again, in case something was cached since: the next page must start empty.
      queryClient.clear()
      void navigate(user.role === 'admin' ? '/app/admin' : '/app/orders')
    },
  })

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 p-6">
      <header className="space-y-2">
        <h1 className="text-2xl font-semibold">SupportOps demo</h1>
        <p className="text-sm text-muted-foreground">
          Explore Veloura Outfitters, a fictional clothing store. As a customer you get your own
          copy of the sample orders for 24 hours.
        </p>
      </header>

      {expired && !login.isError && (
        <p role="status" className="rounded-lg border bg-muted p-3 text-sm">
          Your session has expired. Please sign in again.
        </p>
      )}
      {login.isError && (
        <p role="alert" className="rounded-lg border p-3 text-sm text-destructive">
          {errorMessage(login.error)}
        </p>
      )}

      <div className="flex flex-col gap-3">
        <Button size="lg" disabled={login.isPending} onClick={() => login.mutate(tryAsCustomer)}>
          Try as customer
        </Button>
        <Button
          size="lg"
          variant="outline"
          disabled={login.isPending}
          onClick={() => login.mutate(tryAsAdmin)}
        >
          Try as admin
        </Button>
      </div>
    </main>
  )
}
