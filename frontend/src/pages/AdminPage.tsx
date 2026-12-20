import { SignedInPage } from '@/components/SignedInPage'

/** Shows who is signed in. Uploads, approvals and monitoring arrive in later milestones. */
export default function AdminPage() {
  return (
    <SignedInPage role="admin" title="Admin">
      {(user) => (
        <dl className="grid max-w-sm grid-cols-2 gap-2 rounded-lg border p-4 text-sm">
          <dt className="text-muted-foreground">Role</dt>
          <dd>{user.role}</dd>
          <dt className="text-muted-foreground">Company</dt>
          <dd>{user.tenant_name}</dd>
        </dl>
      )}
    </SignedInPage>
  )
}
