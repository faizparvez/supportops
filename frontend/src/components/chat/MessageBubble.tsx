import type { HumanOffer, Step } from '@/api/chat'
import { Button } from '@/components/ui/button'

import { renderBold } from '@/lib/bold'

import { type Citation, CitationChip } from './CitationChip'
import { TurnSteps } from './TurnSteps'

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
  /** How the message was routed (null before it is known, or after a reload). */
  intent: string | null
  /** The tools that ran for this turn, in order. */
  steps: Step[]
}

// gpt-oss-120b's trained citation style, 【1】 or 【1†L3-L5】. The server saves it as [1]
// (normalise_markers); this shows the same while it streams. Display only: no event changes.
const LENTICULAR_MARKER = /\u3010(\d+)(?:\u2020[^\u3011]*)?\u3011/g

/** The answer as shown: 【n】-style markers read as [n], like the saved text. */
function displayMarkers(text: string): string {
  return text.replace(LENTICULAR_MARKER, '[$1]')
}

interface Props {
  turn: Turn
  onTalkToPerson: () => void
  onRetry: () => void
  /** This is the last turn and the conversation waits for an admin's decision. */
  awaitingApproval?: boolean
}

/**
 * Renders the answer as React text nodes (and `strong` for **bold**), never as HTML, so text from a model or a document
 * can't inject markup (R48). Chips appear only after `done`, once the citation check has passed;
 * until then the answer might still be replaced (R47).
 */
export function MessageBubble({ turn, onTalkToPerson, onRetry, awaitingApproval = false }: Props) {
  return (
    <article className="flex flex-col gap-2" aria-label={turn.question ? `Question: ${turn.question}` : 'Assistant message'}>
      {turn.question && (
        <p className="max-w-[85%] self-end rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm break-words whitespace-pre-wrap text-primary-foreground">
          {turn.question}
        </p>
      )}
      <div className="flex max-w-[92%] flex-col gap-2 self-start rounded-2xl rounded-bl-sm border border-deep/15 bg-white px-3.5 py-2.5 text-sm leading-relaxed break-words shadow-sm">
        <TurnSteps turn={turn} awaitingApproval={awaitingApproval} />
        {turn.text && <p className="whitespace-pre-wrap">{renderBold(displayMarkers(turn.text))}</p>}
        {turn.status === 'done' && turn.citations.length > 0 && (
          <div className="relative flex flex-wrap gap-1.5" aria-label="Sources">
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
            <p role="alert" className="text-danger">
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
