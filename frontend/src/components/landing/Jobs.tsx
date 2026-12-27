import { Check, CircleX, Clock, UserRound } from 'lucide-react'

import { MessageBubble, type Turn } from '@/components/chat/MessageBubble'
import { Button } from '@/components/ui/button'
import { StatusBadge } from '@/components/ui/status-badge'

/** A finished turn with the fields a snippet does not need left empty. */
function turn(fields: Partial<Turn> & Pick<Turn, 'question' | 'text'>): Turn {
  return {
    id: 1,
    status: 'done',
    citations: [],
    suggestions: [],
    humanOffer: null,
    abstained: false,
    contactShown: false,
    errorMessage: null,
    ...fields,
  }
}

const noop = () => undefined

function JobTitle({ id, number, children }: { id: string; number: string; children: React.ReactNode }) {
  return (
    <h3 id={id} className="font-display text-2xl leading-tight font-semibold tracking-tight text-deep md:text-3xl">
      <span className="mr-3 text-primary tabular-nums">{number}</span>
      {children}
    </h3>
  )
}

const RULES = [
  ['Order delivered', 'the order has been delivered'],
  ['Within window', 'the order was delivered within the last 30 days'],
  ['Refundable items', 'the order has items that can be refunded'],
  ['Amount within total', 'the refund is not more than the order total'],
  ['No open refund', 'no other refund is open for this order'],
]

/**
 * The four jobs, each with a piece of the real chat or admin screen. The snippets reuse the app's
 * own components; the customers' words are examples. Layouts differ on purpose: two unequal
 * columns, a large block, then a band.
 */
export function Jobs() {
  return (
    <section id="jobs" aria-labelledby="jobs-title" className="scroll-mt-16 bg-background">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 md:py-28">
        <h2 id="jobs-title" className="max-w-3xl font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance text-deep md:text-5xl">
          What your AI agent does
        </h2>
        <p className="mt-3 text-sm text-muted-foreground">
          The pictures are pieces of the real screens. The customers' words are examples.
        </p>

        <div className="mt-14 grid gap-x-12 gap-y-14 lg:grid-cols-5">
          <article aria-labelledby="job-answer" className="flex flex-col gap-5 lg:col-span-3">
            <div className="max-w-lg">
              <JobTitle id="job-answer" number="1">Answers from your own documents</JobTitle>
              <p className="mt-2 text-muted-foreground">
                Customers see the answer and where it came from. Hover a source to read the passage.
              </p>
            </div>
            <div className="rounded-2xl border bg-card p-4 sm:p-5">
              <MessageBubble
                turn={turn({
                  question: 'How long do I have to return something?',
                  text: "You can request a refund within 30 days of delivery [1]. The window starts on the delivery date on your order, not the date you placed it [1]. Items marked final sale can't be refunded [1].",
                  citations: [
                    {
                      label: 1,
                      chunk_id: 'example',
                      document_id: 'example',
                      title: 'Returns and refunds',
                      excerpt:
                        'You can request a refund within 30 days of delivery. The window starts on the delivery date shown on your order, not the date you placed it.',
                    },
                  ],
                })}
                onTalkToPerson={noop}
                onRetry={noop}
              />
            </div>
          </article>

          <article aria-labelledby="job-order" className="flex flex-col gap-5 lg:col-span-2 lg:pt-10">
            <div>
              <JobTitle id="job-order" number="2">Knows the customer's order</JobTitle>
              <p className="mt-2 text-muted-foreground">
                Status and items, only for the signed-in customer.
              </p>
            </div>
            <div className="rounded-2xl border bg-card p-4 sm:p-5">
              <p className="mb-3 text-sm font-medium">Where is order VO-10029?</p>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 rounded-lg bg-mint p-3.5 text-sm">
                <dt className="text-muted-foreground">Order</dt>
                <dd className="font-semibold">VO-10029</dd>
                <dt className="text-muted-foreground">Status</dt>
                <dd>Processing</dd>
                <dt className="text-muted-foreground">Item</dt>
                <dd>Meridian Runner Sneaker, size 42</dd>
                <dt className="text-muted-foreground">Total</dt>
                <dd className="tabular-nums">$119.00</dd>
              </dl>
            </div>
          </article>
        </div>

        <article
          aria-labelledby="job-refund"
          className="mt-16 rounded-3xl border bg-card p-5 shadow-xs sm:p-8 lg:p-12"
        >
          <div className="max-w-xl">
            <JobTitle id="job-refund" number="3">Prepares refunds. You decide.</JobTitle>
            <p className="mt-3 text-lg text-muted-foreground">
              The agent checks five rules, then waits. Nothing is refunded until you approve it.
            </p>
          </div>
          <div className="mt-8 grid gap-8 md:grid-cols-2 lg:gap-12">
            <div>
              <p className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                What the customer sees
              </p>
              <div className="flex flex-col gap-3 rounded-2xl border bg-background p-4">
                <MessageBubble
                  turn={turn({
                    question: 'I want a refund for order VO-10023. The sneakers are too small.',
                    text: "I've sent your refund request for order VO-10023 ($119.00) to our team for review. I'll let you know here as soon as there is a decision.",
                  })}
                  onTalkToPerson={noop}
                  onRetry={noop}
                />
                <p className="flex items-start gap-3 rounded-xl border border-warning/40 bg-warning-soft p-3 text-sm font-semibold text-warning">
                  <Clock aria-hidden="true" className="mt-0.5 size-5 shrink-0" />
                  <span>
                    Awaiting review
                    <span className="block text-xs font-normal">
                      A team member is checking your refund. This page updates when they decide.
                    </span>
                  </span>
                </p>
              </div>
            </div>

            <div>
              <p className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
                What you see
              </p>
              {/* A picture of the approvals queue, not the queue: `inert` keeps it out of the tab order. */}
              <div
                inert
                role="group"
                aria-label="Example of the approvals queue"
                className="flex flex-col gap-3 rounded-2xl border border-warning/40 bg-background p-4 text-sm"
              >
                <StatusBadge tone="warning" icon={UserRound} className="w-fit font-semibold">
                  Needs your approval
                </StatusBadge>
                <div className="flex items-baseline justify-between gap-4">
                  <p className="font-semibold">Order VO-10023</p>
                  <p className="text-xl font-semibold tabular-nums">$119.00</p>
                </div>
                <p className="text-muted-foreground">1 × Meridian Runner Sneaker (42)</p>
                <p className="rounded-lg bg-muted p-3">
                  <span className="block text-xs font-medium text-muted-foreground">Customer's reason:</span>
                  Too small.
                </p>
                <ol className="flex flex-col gap-1.5">
                  {RULES.map(([name, detail]) => (
                    <li key={name} className="flex items-start gap-2 px-2">
                      <Check aria-label="Passed" className="mt-0.5 size-4 shrink-0 text-success" />
                      <span>
                        <span className="font-medium">{name}:</span>{' '}
                        <span className="text-foreground/80">{detail}</span>
                      </span>
                    </li>
                  ))}
                </ol>
                <div className="flex gap-2">
                  <Button size="lg" className="bg-success text-success-foreground hover:bg-success/85">
                    <Check aria-hidden="true" data-icon="inline-start" />
                    Approve
                  </Button>
                  <Button
                    size="lg"
                    variant="outline"
                    className="border-danger/50 text-danger hover:bg-danger-soft hover:text-danger"
                  >
                    <CircleX aria-hidden="true" data-icon="inline-start" />
                    Reject
                  </Button>
                </div>
              </div>
            </div>
          </div>
          <p className="mt-6 border-t pt-4 text-sm text-muted-foreground">
            After you decide, the customer is told. In this demo the refund is a mock: no real money
            moves.
          </p>
        </article>

        <article
          aria-labelledby="job-human"
          className="mt-16 grid items-center gap-8 border-t pt-12 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] md:gap-14"
        >
          <div>
            <JobTitle id="job-human" number="4">Passes hard cases to your team</JobTitle>
            <p className="mt-3 text-muted-foreground">
              Complaints and requests for a person become a ticket, and the customer is told.
            </p>
          </div>
          <div className="rounded-2xl border bg-card p-4 sm:p-5">
            <MessageBubble
              turn={turn({
                question: "My jacket arrived damaged and I'd like to speak to someone.",
                text: "I've passed this to our support team (ticket 3f9a1c27). A person will follow up with you. You can keep chatting with me in the meantime.",
              })}
              onTalkToPerson={noop}
              onRetry={noop}
            />
          </div>
        </article>
      </div>
    </section>
  )
}
