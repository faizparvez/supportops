import type { HumanOffer } from '@/api/chat'
import { Button } from '@/components/ui/button'

import { type Citation, CitationChip } from './CitationChip'

/** One question and its answer, as the page keeps it while and after it streams. */
export interface Turn {
  id: number
  question: string
  text: string
  status: 'streaming' | 'done' | 'error'
  citations: Citation[]
  suggestions: string[]
  humanOffer: HumanOffer | null
  abstained: boolean
  contactShown: boolean
  errorMessage: string | null
}

interface Props {
  turn: Turn
  onTalkToPerson: () => void
  onRetry: () => void
}

/**
 * Renders the answer as a React text node, never as HTML, so text from a model or a document
 * can't inject markup (R48). Chips appear only after `done`, once the citation check has passed;
 * until then the answer might still be replaced (R47).
 */
export function MessageBubble({ turn, onTalkToPerson, onRetry }: Props) {
  return (
    <article className="flex flex-col gap-2" aria-label={`Question: ${turn.question}`}>
      <p className="self-end rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground">
        {turn.question}
      </p>
      <div className="flex flex-col gap-2 self-start rounded-lg border px-3 py-2 text-sm">
        {turn.text && <p className="whitespace-pre-wrap">{turn.text}</p>}
        {turn.status === 'streaming' && (
          <p role="status" className="text-xs text-muted-foreground">
            Checking sources...
          </p>
        )}
        {turn.status === 'done' && turn.citations.length > 0 && (
          <div className="flex flex-wrap gap-1.5" aria-label="Sources">
            {turn.citations.map((citation) => (
              <CitationChip key={citation.label} citation={citation} />
            ))}
          </div>
        )}
        {turn.status === 'done' && turn.abstained && turn.humanOffer && (
          <div>
            {turn.contactShown ? (
              <p>You can reach a person at {turn.humanOffer.contact}.</p>
            ) : (
              <Button variant="outline" size="sm" onClick={onTalkToPerson}>
                {turn.humanOffer.label}
              </Button>
            )}
          </div>
        )}
        {turn.status === 'error' && (
          <div className="flex items-center gap-2">
            <p role="alert" className="text-destructive">
              {turn.errorMessage}
            </p>
            <Button variant="outline" size="sm" onClick={onRetry}>
              Try again
            </Button>
          </div>
        )}
      </div>
    </article>
  )
}
