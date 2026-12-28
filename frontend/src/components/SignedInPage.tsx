import { useMutation, useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Navigate, useNavigate } from 'react-router'

import { fetchMe, logout, type Role, type UserInfo } from '@/api/auth'
import { UnauthorizedError } from '@/api/client'
import { SessionExpired } from '@/components/SessionExpired'
import { Mark } from '@/components/site/Logo'
import { Button } from '@/components/ui/button'
import { usePageMeta } from '@/hooks/usePageMeta'
import { errorMessage } from '@/lib/errors'
import { SITE_DESCRIPTION } from '@/lib/siteMeta'

interface Props {
  role: Role
  title: string
  children: (user: UserInfo) => ReactNode
}

/**
 * Frame of every page that needs a session. Only shows the right page to the right role; what
 * each role may read is enforced by the API.
 */
export function SignedInPage({ role, title, children }: Props) {
  usePageMeta(`${title} | SupportOps`, SITE_DESCRIPTION)
  const navigate = useNavigate()
  const me = useQuery({ queryKey: ['me'], queryFn: fetchMe })
  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: () => void navigate('/app/login'), // which clears the query cache
  })

  if (me.error instanceof UnauthorizedError) return <SessionExpired />
  if (me.data && me.data.role !== role) {
    return <Navigate to={me.data.role === 'admin' ? '/app/admin' : '/app/orders'} replace />
  }

  return (
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col gap-5 px-4 py-5 sm:px-6">
      <header className="flex items-center justify-between gap-3 rounded-xl border bg-card px-4 py-3 shadow-xs">
        <div className="flex min-w-0 items-center gap-3">
          <Mark className="size-9 shrink-0" />
          <div className="min-w-0">
            <p className="truncate text-xs font-medium text-muted-foreground">
              {me.data?.tenant_name ?? 'SupportOps'}
            </p>
            <h1 className="truncate font-display text-xl font-semibold leading-tight tracking-tight">{title}</h1>
          </div>
        </div>
        <Button variant="outline" disabled={signOut.isPending} onClick={() => signOut.mutate()}>
          Sign out
        </Button>
      </header>
      {signOut.isError && <ErrorNotice error={signOut.error} />}
      {me.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {me.isError && <ErrorNotice error={me.error} />}
      {me.data && children(me.data)}
    </main>
  )
}

export function ErrorNotice({ error }: { error: unknown }) {
  return (
    <p role="alert" className="rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
      {errorMessage(error)}
    </p>
  )
}
