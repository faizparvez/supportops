import { useId } from 'react'

export interface Citation {
  label: number
  chunk_id: string
  document_id: string
  title: string
  excerpt: string
}

/**
 * One source of an answer: its label and document title, with the cited passage in a tooltip.
 * A real <button>, so keyboard users can focus it and see the excerpt too; the tooltip is its
 * accessible description, so screen readers read it as well (R47). The tooltip is a sibling,
 * not a child, so the excerpt doesn't become part of the button's name.
 */
export function CitationChip({ citation }: { citation: Citation }) {
  const tooltipId = useId()
  return (
    <span className="group relative inline-block">
      <button
        type="button"
        aria-describedby={tooltipId}
        className="peer rounded-full border px-2.5 py-0.5 text-xs text-muted-foreground hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        [{citation.label}] {citation.title}
      </button>
      <span
        role="tooltip"
        id={tooltipId}
        className="invisible absolute bottom-full left-0 z-10 mb-1 w-72 rounded-md border bg-background p-2 text-xs text-foreground shadow-md group-hover:visible peer-focus-visible:visible"
      >
        {citation.excerpt}
      </span>
    </span>
  )
}
