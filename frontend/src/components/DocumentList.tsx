import { useQuery } from '@tanstack/react-query'

import { UnauthorizedError } from '@/api/client'
import { type DocumentStatus, type DocumentSummary, fetchDocuments } from '@/api/documents'
import { SessionExpired } from '@/components/SessionExpired'
import { ErrorNotice } from '@/components/SignedInPage'

/** How often the list refreshes while the worker still has something to do (R35). */
const POLL_MS = 3000

const ACTIVE: ReadonlySet<DocumentStatus> = new Set(['queued', 'processing'])

const STATUS_LABELS: Record<DocumentStatus, string> = {
  queued: 'Queued',
  processing: 'Processing',
  indexed: 'Indexed',
  failed: 'Failed',
}

const dateFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })

/** Poll only while a document can still change, so an idle page sends no requests. */
function pollInterval(documents: DocumentSummary[] | undefined): number | false {
  return documents?.some((d) => ACTIVE.has(d.status)) ? POLL_MS : false
}

export function DocumentList() {
  const documents = useQuery({
    queryKey: ['documents'],
    queryFn: fetchDocuments,
    refetchInterval: (query) => pollInterval(query.state.data),
  })

  if (documents.error instanceof UnauthorizedError) return <SessionExpired />
  if (documents.isError) return <ErrorNotice error={documents.error} />
  if (documents.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>
  if (documents.data.length === 0) return <p className="text-sm">No documents yet.</p>
  return (
    <div className="flex flex-col gap-2">
      {documents.data.map((document) => (
        <DocumentRow key={document.id} document={document} />
      ))}
    </div>
  )
}

/** Title and error are rendered as text nodes only: both can contain anything (R35). */
function DocumentRow({ document }: { document: DocumentSummary }) {
  return (
    <article
      aria-label={`Document ${document.title}`}
      className="flex flex-col gap-1 rounded-lg border border-deep/15 bg-white p-3 text-sm shadow-sm"
    >
      <div className="flex items-center justify-between gap-4">
        <h3 className="font-medium break-all">{document.title}</h3>
        <span className="rounded-full bg-muted px-2.5 py-0.5 text-xs">
          {STATUS_LABELS[document.status]}
        </span>
      </div>
      <div className="flex flex-wrap gap-x-4 text-muted-foreground">
        <span>{document.source_type.toUpperCase()}</span>
        {document.status === 'indexed' && <span>{document.chunk_count} chunks</span>}
        <span>Updated {dateFormat.format(new Date(document.updated_at))}</span>
      </div>
      {document.error && <p className="text-destructive">{document.error}</p>}
    </article>
  )
}
