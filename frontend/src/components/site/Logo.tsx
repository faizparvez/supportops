/**
 * The mark: a speech bubble with a check, drawn inline so there is no image to load. `onDark`
 * swaps the colours so the tile stays visible on a deep teal background.
 */
export function Mark({ className = 'size-7', onDark = false }: { className?: string; onDark?: boolean }) {
  return (
    <svg viewBox="0 0 28 28" aria-hidden="true" className={className}>
      <rect width="28" height="28" rx="8" className={onDark ? 'fill-deep-accent' : 'fill-deep'} />
      <path
        d="M8 9.5a2.5 2.5 0 0 1 2.5-2.5h7A2.5 2.5 0 0 1 20 9.5v5a2.5 2.5 0 0 1-2.5 2.5H13l-3.2 2.6a.4.4 0 0 1-.65-.3V17A2.5 2.5 0 0 1 8 14.5z"
        className={onDark ? 'fill-deep' : 'fill-deep-accent'}
      />
      <path d="m11.3 12 1.7 1.7 3.2-3.2" className={onDark ? 'fill-none stroke-deep-accent' : 'fill-none stroke-deep'} strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  )
}
