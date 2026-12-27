import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'

import { backToCustomer } from '@/api/auth'
import { ApprovalsQueue } from '@/components/admin/ApprovalsQueue'
import { DocumentList } from '@/components/DocumentList'
import { SignedInPage } from '@/components/SignedInPage'
import { UploadForm } from '@/components/UploadForm'
import { Button } from '@/components/ui/button'
import { errorMessage } from '@/lib/errors'

/** A demo admin who came from a customer chat gets their customer session back. */
function BackToChat() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const back = useMutation({
    mutationFn: backToCustomer,
    onSuccess: () => {
      queryClient.clear() // the cached 'me' and queue belong to the admin session
      void navigate('/app/chat')
    },
  })
  return (
    <div className="flex items-center gap-3">
      <Button variant="outline" disabled={back.isPending} onClick={() => back.mutate()}>
        Back to my chat
      </Button>
      {back.isError && (
        <p role="alert" className="text-sm text-destructive">
          {errorMessage(back.error)}
        </p>
      )}
    </div>
  )
}

/** Who is signed in, the refund approvals queue and the tenant's documents. */
export default function AdminPage() {
  return (
    <SignedInPage role="admin" title="Admin">
      {(user) => (
        <div className="flex flex-col gap-6">
          <dl className="grid max-w-sm grid-cols-2 gap-2 rounded-lg border p-4 text-sm">
            <dt className="text-muted-foreground">Role</dt>
            <dd>{user.role}</dd>
            <dt className="text-muted-foreground">Company</dt>
            <dd>{user.tenant_name}</dd>
          </dl>
          {user.can_return_to_customer && <BackToChat />}
          <section className="flex flex-col gap-3" aria-labelledby="approvals-heading">
            <h2 id="approvals-heading" className="text-lg font-semibold">
              Refund approvals
            </h2>
            <ApprovalsQueue />
          </section>
          <section className="flex flex-col gap-3" aria-labelledby="documents-heading">
            <h2 id="documents-heading" className="text-lg font-semibold">
              Documents
            </h2>
            {user.can_upload ? (
              <UploadForm />
            ) : (
              <p className="text-sm text-muted-foreground">Uploads are disabled in the demo.</p>
            )}
            <DocumentList />
          </section>
        </div>
      )}
    </SignedInPage>
  )
}
