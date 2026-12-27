import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ShieldCheck, ShoppingBag } from 'lucide-react'
import { type FormEvent, useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router'

import { SiteHeader } from '@/components/site/SiteHeader'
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

  const [staffOpen, setStaffOpen] = useState(false)

  return (
    <div className="flex min-h-screen flex-col bg-background">
      <SiteHeader minimal />
      {/* The grid sits in the header's own max-w-6xl box, so the logo and the text below it share
          one left edge. On wide screens the deep panel is a full-bleed backdrop that ends at the
          column boundary: from the page edge to the container's left plus 5/11 of its width. */}
      <div className="relative flex-1">
        <div
          aria-hidden="true"
          className="absolute inset-y-0 left-0 hidden w-[calc(max(0px,(100%-72rem)/2)+min(100%,72rem)*5/11)] bg-deep lg:block"
        />
        <div className="relative mx-auto grid h-full max-w-6xl lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
        <aside className="bg-deep text-deep-foreground lg:bg-transparent">
          <div className="flex h-full max-w-xl flex-col justify-center gap-8 px-4 py-10 sm:px-6 lg:max-w-lg lg:pr-10 lg:py-16">
            <div className="space-y-4">
              <h1 className="font-display text-4xl leading-[1.06] font-semibold tracking-tight text-balance md:text-5xl">
                Try the agent in a demo store.
              </h1>
              <p className="text-deep-muted">
                Explore Veloura Outfitters, a fictional clothing store. As a customer you get your
                own copy of the sample orders for 24 hours.
              </p>
            </div>
            <ol className="hidden flex-col gap-4 sm:flex">
              {[
                ['Ask', 'about returns, sizing or delivery, and open the sources it cites.'],
                ['Look up', 'a sample order, or ask for a refund on one.'],
                ['Approve', 'the refund as the admin, and see the customer get the reply.'],
              ].map(([verb, rest], i) => (
                <li key={verb} className="flex gap-4">
                  <span className="font-display text-2xl leading-none font-semibold text-deep-accent tabular-nums">
                    {i + 1}
                  </span>
                  <span>
                    <span className="font-semibold">{verb}</span>{' '}
                    <span className="text-deep-muted">{rest}</span>
                  </span>
                </li>
              ))}
            </ol>
            <p className="text-sm text-deep-muted">Portfolio demo. Refunds are mock: no real money moves.</p>
          </div>
        </aside>

        <main className="flex items-center">
          <div className="mx-auto flex w-full max-w-md flex-col gap-5 px-4 py-10 sm:px-6 lg:mx-0 lg:max-w-lg lg:px-12">
            <h2 className="font-display text-2xl font-semibold tracking-tight">Choose how to start</h2>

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
              <div className="flex flex-col gap-3 rounded-2xl border border-primary/30 bg-mint p-5">
                <p className="flex items-start gap-2.5 text-sm text-deep">
                  <ShoppingBag aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
                  Chat with the assistant, browse sample orders and ask for a refund.
                </p>
                <Button size="lg" className="h-12 text-base" disabled={busy} onClick={() => login.mutate(tryAsCustomer)}>
                  Try as customer
                </Button>
              </div>
              <div className="flex flex-col gap-3 rounded-2xl border bg-card p-5">
                <p className="flex items-start gap-2.5 text-sm text-muted-foreground">
                  <ShieldCheck aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
                  Review refund requests and see the policy checks, then approve or reject.
                </p>
                <Button
                  size="lg"
                  variant="outline"
                  className="h-12 border-primary text-base text-primary hover:bg-primary-soft hover:text-primary-soft-foreground"
                  disabled={busy}
                  onClick={() => login.mutate(tryAsAdmin)}
                >
                  Try as admin
                </Button>
              </div>
            </div>

            <div className="flex flex-col gap-3 border-t pt-4">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="w-fit text-muted-foreground"
                aria-expanded={staffOpen}
                aria-controls="staff-sign-in"
                disabled={busy}
                onClick={() => setStaffOpen((open) => !open)}
              >
                Staff sign-in
              </Button>
              {staffOpen && (
                <div id="staff-sign-in">
                  <AdminSignIn
                    disabled={busy}
                    error={adminSignIn.isError ? adminLoginErrorMessage(adminSignIn.error) : null}
                    onSubmit={(credentials) => adminSignIn.mutate(credentials)}
                  />
                </div>
              )}
            </div>
          </div>
        </main>
        </div>
      </div>
    </div>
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
