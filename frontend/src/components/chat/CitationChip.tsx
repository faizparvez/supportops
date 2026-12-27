import { FileText } from 'lucide-react'
import { useId } from 'react'

export interface Citation {
  label: number
  chunk_id: string
  document_id: string
  title: string
  /** Missing on citations saved with a conversation: only the live stream sends it. */
  excerpt?: string
}

/** Hide leading Markdown heading marks (`## Returns`) in the excerpt. Display only. */
const plainExcerpt = (text: string) => text.replace(/^[ \t]*#{1,6}[ \t]*/gm, '')

/**
 * One source of an answer: its label and document title, with the cited passage in a tooltip.
 * A real <button>, so keyboard users can focus it and see the excerpt too; the tooltip is its
 * accessible description, so screen readers read it as well (R47). The tooltip is a sibling,
 * not a child, so the excerpt doesn't become part of the button's name.
 */
export function CitationChip({ citation }: { citation: Citation }) {
  const tooltipId = useId()
  const excerpt = citation.excerpt === undefined ? null : plainExcerpt(citation.excerpt)
  return (
    <span className="group inline-block max-w-full">
      <button
        type="button"
        aria-describedby={excerpt === null ? undefined : tooltipId}
        className="peer inline-flex max-w-full items-center gap-1 rounded-full border bg-primary-soft px-2.5 py-0.5 text-xs text-primary-soft-foreground hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        <FileText aria-hidden="true" className="size-3 shrink-0" />
        <span className="truncate">
          [{citation.label}] {citation.title}
        </span>
      </button>
      {excerpt !== null && (
        <span
          role="tooltip"
          id={tooltipId}
          // Sized by the Sources row (its parent is `relative`), so it never runs past a 360 px screen.
          className="invisible absolute inset-x-0 bottom-full z-10 mb-1 max-h-40 max-w-md overflow-y-auto rounded-md border bg-popover p-2 text-xs whitespace-pre-wrap text-popover-foreground shadow-md group-hover:visible peer-focus-visible:visible"
        >
          {excerpt}
        </span>
      )}
    </span>
  )
}
