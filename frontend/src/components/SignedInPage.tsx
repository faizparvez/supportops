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
    <div className="flex min-h-screen flex-col bg-mint">
      <header className="bg-deep text-deep-foreground">
        <div className="mx-auto flex max-w-3xl items-center justify-between gap-3 px-4 py-5 sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <Mark onDark className="size-9 shrink-0" />
            <div className="min-w-0">
              <p className="truncate text-xs font-medium text-deep-muted">
                {me.data?.tenant_name ?? 'SupportOps'}
              </p>
              <h1 className="truncate font-display text-xl leading-tight font-semibold tracking-tight text-white">{title}</h1>
            </div>
          </div>
          <Button
            variant="outline"
            className="border-deep-muted/50 bg-transparent text-deep-foreground hover:bg-white/10 hover:text-deep-foreground"
            disabled={signOut.isPending}
            onClick={() => signOut.mutate()}
          >
            Sign out
          </Button>
        </div>
      </header>
      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-5 px-4 py-5 sm:px-6">
      {signOut.isError && <ErrorNotice error={signOut.error} />}
      {me.isPending && <p className="text-sm text-muted-foreground">Loading…</p>}
      {me.isError && <ErrorNotice error={me.error} />}
      {me.data && children(me.data)}
      </main>
    </div>
  )
}

export function ErrorNotice({ error }: { error: unknown }) {
  return (
    <p role="alert" className="rounded-lg border border-danger/30 bg-danger-soft p-3 text-sm text-danger">
      {errorMessage(error)}
    </p>
  )
}
