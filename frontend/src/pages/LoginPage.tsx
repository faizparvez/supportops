import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ShieldCheck, ShoppingBag } from 'lucide-react'
import { type FormEvent, useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'

import { adminLogin, tryAsAdmin, tryAsCustomer, type UserInfo } from '@/api/auth'
import { Button } from '@/components/ui/button'
import { adminLoginErrorMessage, errorMessage } from '@/lib/errors'

const inputClass =
  'rounded-md border border-input bg-card px-3 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/30'

/**
 * One-click demo login, plus a small password form for the upload admin (spec 03, R37). The
 * demo accounts have no password, so the form only works for real seeded admins.
 */
export default function LoginPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const expired = (useLocation().state as { expired?: boolean } | null)?.expired === true

  // Logout and an expired session both end here, so this is where the old session's data goes.
  // Not on the page being left: its queries are still in use and would refetch at once.
  useEffect(() => queryClient.clear(), [queryClient])

  const openHome = (user: UserInfo) => {
    // Again, in case something was cached since: the next page must start empty.
    queryClient.clear()
    void navigate(user.role === 'admin' ? '/app/admin' : '/app/orders')
  }
  const login = useMutation({
    mutationFn: (signIn: typeof tryAsCustomer) => signIn(),
    onSuccess: openHome,
  })
  const adminSignIn = useMutation({ mutationFn: adminLogin, onSuccess: openHome })
  const busy = login.isPending || adminSignIn.isPending

  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-6 px-4 py-8">
      <header className="space-y-2">
        <h1 className="text-3xl font-semibold tracking-tight">SupportOps demo</h1>
        <p className="text-sm text-muted-foreground">
          Explore Veloura Outfitters, a fictional clothing store. As a customer you get your own
          copy of the sample orders for 24 hours.
        </p>
      </header>

      {expired && !login.isError && (
        <p role="status" className="rounded-lg border border-warning/30 bg-warning-soft p-3 text-sm text-warning">
          Your session has expired. Please sign in again.
        </p>
      )}
      {login.isError && (
        <p role="alert" className="rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
          {errorMessage(login.error)}
        </p>
      )}

      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-3 rounded-xl border bg-card p-4 shadow-xs">
          <p className="flex items-start gap-2 text-sm text-muted-foreground">
            <ShoppingBag aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
            Chat with the assistant, browse sample orders and ask for a refund.
          </p>
          <Button size="lg" className="h-11 text-base" disabled={busy} onClick={() => login.mutate(tryAsCustomer)}>
            Try as customer
          </Button>
        </div>
        <div className="flex flex-col gap-3 rounded-xl border bg-card p-4 shadow-xs">
          <p className="flex items-start gap-2 text-sm text-muted-foreground">
            <ShieldCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
            Review refund requests and see the policy checks, then approve or reject.
          </p>
          <Button
            size="lg"
            variant="outline"
            className="h-11 border-primary text-base text-primary hover:bg-primary-soft hover:text-primary-soft-foreground"
            disabled={busy}
            onClick={() => login.mutate(tryAsAdmin)}
          >
            Try as admin
          </Button>
        </div>
      </div>

      <AdminSignIn
        disabled={busy}
        error={adminSignIn.isError ? adminLoginErrorMessage(adminSignIn.error) : null}
        onSubmit={(credentials) => adminSignIn.mutate(credentials)}
      />
    </main>
  )
}

interface AdminSignInProps {
  disabled: boolean
  error: string | null
  onSubmit: (credentials: { tenant: string; email: string; password: string }) => void
}

/** The failure message is the same for every wrong field, so it can't confirm an account. */
function AdminSignIn({ disabled, error, onSubmit }: AdminSignInProps) {
  const [tenant, setTenant] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    onSubmit({ tenant: tenant.trim(), email: email.trim(), password })
  }

  return (
    <form
      aria-label="Admin sign-in"
      onSubmit={submit}
      className="flex flex-col gap-2.5 rounded-lg border bg-card/60 p-3 text-xs"
    >
      <h2 className="text-sm font-medium">Admin sign-in</h2>
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
      <label className="flex flex-col gap-1">
        Company
        <input
          className={inputClass}
          value={tenant}
          onChange={(e) => setTenant(e.target.value)}
          placeholder="veloura"
          autoComplete="organization"
          required
        />
      </label>
      <label className="flex flex-col gap-1">
        Email
        <input
          className={inputClass}
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          autoComplete="username"
          required
        />
      </label>
      <label className="flex flex-col gap-1">
        Password
        <input
          className={inputClass}
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          autoComplete="current-password"
          required
        />
      </label>
      <Button type="submit" variant="secondary" size="sm" disabled={disabled}>
        Sign in
      </Button>
    </form>
  )
}
