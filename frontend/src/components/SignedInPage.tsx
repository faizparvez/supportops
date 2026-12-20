import { useMutation, useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Navigate, useNavigate } from 'react-router'

import { fetchMe, logout, type Role, type UserInfo } from '@/api/auth'
import { UnauthorizedError } from '@/api/client'
import { SessionExpired } from '@/components/SessionExpired'
import { Button } from '@/components/ui/button'
import { errorMessage } from '@/lib/errors'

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
    <main className="mx-auto flex min-h-screen max-w-3xl flex-col gap-6 p-6">
      <header className="flex items-center justify-between gap-4">
        <div>
          <p className="text-sm text-muted-foreground">{me.data?.tenant_name ?? 'SupportOps'}</p>
          <h1 className="text-2xl font-semibold">{title}</h1>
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
    <p role="alert" className="rounded-lg border p-3 text-sm text-destructive">
      {errorMessage(error)}
    </p>
  )
}
