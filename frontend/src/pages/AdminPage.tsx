import { DocumentList } from '@/components/DocumentList'
import { SignedInPage } from '@/components/SignedInPage'
import { UploadForm } from '@/components/UploadForm'

/** Who is signed in and the tenant's documents. Approvals and monitoring arrive later. */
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
