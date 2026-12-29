import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router'

import { backToCustomer } from '@/api/auth'
import { ActivityLog } from '@/components/admin/ActivityLog'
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

/** Who is signed in, the refund approvals queue, the agent's activity and the documents. */
export default function AdminPage() {
  return (
    <SignedInPage role="admin" title="Admin">
      {(user) => (
        <div className="flex flex-col gap-6">
          {user.can_return_to_customer && <BackToChat />}
          <section className="flex flex-col gap-3" aria-labelledby="approvals-heading">
            <h2 id="approvals-heading" className="text-base font-semibold">
              Refund approvals
            </h2>
            <ApprovalsQueue />
          </section>
          <section className="flex flex-col gap-3" aria-labelledby="activity-heading">
            <h2 id="activity-heading" className="text-base font-semibold">
              Agent activity
            </h2>
            <ActivityLog />
          </section>
          <section className="flex flex-col gap-3" aria-labelledby="documents-heading">
            <h2 id="documents-heading" className="text-base font-semibold">
              Documents
            </h2>
            {user.can_upload ? (
              <UploadForm />
            ) : (
              <p className="text-sm text-muted-foreground">Uploads are disabled in the demo.</p>
            )}
            <DocumentList />
          </section>
          <dl className="flex flex-wrap gap-x-4 gap-y-1 border-t pt-3 text-xs text-muted-foreground">
            <dt>Role</dt>
            <dd className="mr-4 font-medium text-foreground">{user.role}</dd>
            <dt>Company</dt>
            <dd className="font-medium text-foreground">{user.tenant_name}</dd>
          </dl>
        </div>
      )}
    </SignedInPage>
  )
}
