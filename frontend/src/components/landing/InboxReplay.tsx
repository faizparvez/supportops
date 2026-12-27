import { Check, CircleX, Package, Pause, Play, UserRound, type LucideIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { StatusBadge, type Tone } from '@/components/ui/status-badge'
import { usePlayback } from '@/hooks/usePlayback'
import { cn } from 'cn'

/**
 * The hero's support inbox. Five messages arrive one by one and the agent resolves each; one
 * refund stops at "Needs your approval" until a person approves it. The conversation is an
 * example (order numbers are the demo store's seeded orders), and no fixed customer is named.
 */

interface Row {
  question: string
  reply: string
  status?: { tone: Tone; icon: LucideIcon; text: string }
}

const ROWS: Row[] = [
  {
    question: 'How long does delivery take?',
    reply: 'Standard delivery takes 3 to 5 business days. Express takes 1 to 2.',
    status: { tone: 'success', icon: Check, text: 'Answered' },
  },
  {
    question: 'Where is my order VO-10026?',
    reply: 'It has shipped and is on its way to you.',
    status: { tone: 'info', icon: Package, text: 'Order found' },
  },
  {
    question: 'I want a refund for VO-10023. The sneakers are too small.',
    reply: 'Your refund of $119.00 is prepared and passes our return policy.',
  },
  {
    question: 'Do you have a sizing guide?',
    reply: 'Yes. Here is what the sizing guide says for your size.',
    status: { tone: 'success', icon: Check, text: 'Answered' },
  },
  {
    question: 'My jacket arrived damaged. Can I speak to someone?',
    reply: "I've passed this to the team with the details, so you won't have to repeat them.",
    status: { tone: 'warning', icon: UserRound, text: 'Passed to a person' },
  },
]
const REFUND_ROW = 2

/**
 * How far each row has got at each frame. 0 hidden, 1 message arrived, 2 resolved. The refund row
 * has two more: 3 waiting for approval, 4 approved. The last frame is the finished inbox.
 */
const PHASES: number[][] = [
  [2, 0, 0, 0, 0],
  [2, 1, 0, 0, 0],
  [2, 2, 0, 0, 0],
  [2, 2, 1, 0, 0],
  [2, 2, 3, 0, 0],
  [2, 2, 4, 0, 0],
  [2, 2, 4, 1, 0],
  [2, 2, 4, 2, 0],
  [2, 2, 4, 2, 1],
  [2, 2, 4, 2, 2],
]
const INBOX_FRAME_MS = [1800, 1100, 900, 1100, 3000, 1600, 1100, 900, 1100, 5200]

/** Visible or hidden, with a short fade. Hidden content keeps its space, so nothing moves. */
function reveal(shown: boolean) {
  return {
    style: { visibility: shown ? 'visible' : 'hidden', opacity: shown ? 1 : 0 } as const,
    className: cn(
      'transition-[opacity,transform,visibility] duration-300 ease-out motion-reduce:transition-none',
      !shown && 'translate-y-1.5 motion-reduce:translate-y-0',
    ),
  }
}

export function InboxReplay() {
  const { frame, playing, toggle } = usePlayback(INBOX_FRAME_MS)
  const phases = PHASES[frame]

  return (
    <figure
      aria-labelledby="inbox-title"
      className="overflow-hidden rounded-2xl bg-card text-card-foreground shadow-xl ring-1 ring-black/10"
    >
      <figcaption className="flex items-center justify-between gap-3 border-b px-4 py-3 sm:px-5">
        <span className="flex items-center gap-2.5">
          <span id="inbox-title" className="font-display text-base font-semibold">
            Support inbox
          </span>
          <span className="rounded-full bg-mint px-2.5 py-0.5 text-xs font-semibold text-primary-soft-foreground">
            Example
          </span>
        </span>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={toggle}
          aria-label={playing ? 'Pause the example' : 'Play the example'}
        >
          {playing ? <Pause aria-hidden="true" /> : <Play aria-hidden="true" />}
          {playing ? 'Pause' : 'Play'}
        </Button>
      </figcaption>

      <ol className="divide-y">
        {ROWS.map((row, i) => {
          const phase = phases[i]
          const arrived = reveal(phase >= 1)
          const resolved = reveal(phase >= 2 || (i === REFUND_ROW && phase >= 3))
          const reply = (
            <p className="flex items-start gap-2 text-sm leading-snug text-muted-foreground">
              <span aria-hidden="true" className="mt-1.5 size-1.5 shrink-0 rounded-full bg-primary" />
              <span>
                <span className="sr-only">Agent: </span>
                {row.reply}
              </span>
            </p>
          )
          return (
            <li key={row.question} className="px-4 py-3 sm:px-5">
              <p
                style={arrived.style}
                className={cn('text-[0.95rem] leading-snug font-medium', arrived.className)}
              >
                <span className="sr-only">Customer: </span>
                {row.question}
              </p>
              <div style={resolved.style} className={cn('mt-1', resolved.className)}>
                {row.status ? (
                  // A status sits beside the reply from the small breakpoint up, to save height.
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between sm:gap-4">
                    {reply}
                    <StatusBadge
                      tone={row.status.tone}
                      icon={row.status.icon}
                      className="w-fit shrink-0"
                    >
                      {row.status.text}
                    </StatusBadge>
                  </div>
                ) : (
                  <>
                    {reply}
                    <div className="mt-2 grid min-h-8 items-center">
                      <div
                        style={{ visibility: phase === 3 ? 'visible' : 'hidden' }}
                        className="col-start-1 row-start-1 flex flex-wrap items-center gap-2"
                      >
                        <StatusBadge tone="warning" icon={UserRound} className="font-semibold">
                          Needs your approval
                        </StatusBadge>
                        {/* A picture of the buttons, not live ones. */}
                        <span inert className="flex gap-2">
                          <Button
                            size="sm"
                            className="bg-success text-success-foreground hover:bg-success/85"
                          >
                            <Check aria-hidden="true" data-icon="inline-start" />
                            Approve
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            className="border-danger/50 text-danger hover:bg-danger-soft hover:text-danger"
                          >
                            <CircleX aria-hidden="true" data-icon="inline-start" />
                            Reject
                          </Button>
                        </span>
                      </div>
                      <div
                        style={{ visibility: phase === 4 ? 'visible' : 'hidden' }}
                        className="col-start-1 row-start-1"
                      >
                        <StatusBadge tone="success" icon={Check} className="w-fit">
                          Refund approved
                        </StatusBadge>
                      </div>
                    </div>
                  </>
                )}
              </div>
            </li>
          )
        })}
      </ol>
      <p className="border-t bg-muted/60 px-4 py-2 text-xs text-muted-foreground sm:px-5">
        Example with a fictional store. Refunds in the demo are mock: no real money moves.
      </p>
    </figure>
  )
}
