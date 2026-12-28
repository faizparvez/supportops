import { Check, FileText, UserRound } from 'lucide-react'

import { StatusBadge } from '@/components/ui/status-badge'

import { Reveal } from './Reveal'

const DOCS = ['returns-and-refunds.md', 'shipping.md', 'faq.md']

/** Three connected steps for a business owner, drawn as one line down (phones) or across (desktop). */
export function Workflow() {
  return (
    <section id="how" aria-labelledby="how-title" className="scroll-mt-16 bg-mint">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 md:py-28">
        <Reveal><h2 id="how-title" className="max-w-3xl font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance text-deep md:text-5xl">
          How your business uses it
        </h2></Reveal>

        <ol className="mt-14 grid gap-12 md:grid-cols-3 md:gap-0">
          <Reveal as="li" className="relative md:pr-10">
            <Step n="1" title="Add your policies and FAQs">
              Upload PDF or Markdown files. The agent reads them and answers from them.
            </Step>
            <ul aria-label="Example documents" className="mt-5 flex flex-col gap-2">
              {DOCS.map((name) => (
                <li key={name} className="flex items-center justify-between gap-3 rounded-lg border border-deep/15 bg-white px-3 py-2 text-sm">
                  <span className="flex min-w-0 items-center gap-2 font-mono">
                    <FileText aria-hidden="true" className="size-4 shrink-0 text-primary" />
                    <span className="truncate">{name}</span>
                  </span>
                  <StatusBadge tone="success" icon={Check}>
                    Indexed
                  </StatusBadge>
                </li>
              ))}
            </ul>
          </Reveal>

          <Reveal as="li" delay={80} className="relative md:border-l md:border-deep/20 md:px-10">
            <Step n="2" title="Customers chat">
              They ask questions, check orders and request refunds.
            </Step>
            <p className="mt-5 w-fit max-w-full rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm text-primary-foreground md:ml-auto">
              Where is my order VO-10026?
            </p>
            <p className="mt-2 w-fit max-w-full rounded-2xl rounded-bl-sm border bg-white px-3.5 py-2 text-sm">
              It has shipped and is on its way to you.
            </p>
          </Reveal>

          <Reveal as="li" delay={160} className="relative md:border-l md:border-deep/20 md:pl-10">
            <Step n="3" title="You approve what matters">
              Refunds wait for you. Hard cases reach your team as a ticket.
            </Step>
            <div className="mt-5 flex flex-col gap-2 rounded-xl border border-warning/40 bg-white p-3.5 text-sm">
              <StatusBadge tone="warning" icon={UserRound} className="w-fit font-semibold">
                Needs your approval
              </StatusBadge>
              <p>Refund of $119.00 for order VO-10023</p>
            </div>
          </Reveal>
        </ol>

        <p className="mt-12 max-w-xl border-l-4 border-primary pl-4 text-deep">
          Uploads are off in the public demo. It comes with a fictional store's documents already
          loaded.
        </p>
      </div>
    </section>
  )
}

function Step({ n, title, children }: { n: string; title: string; children: React.ReactNode }) {
  return (
    <div>
      <p className="font-display text-6xl leading-none font-semibold text-primary tabular-nums" aria-hidden="true">
        {n}
      </p>
      <h3 className="mt-3 font-display text-2xl font-semibold tracking-tight text-deep">{title}</h3>
      <p className="mt-2 text-muted-foreground">{children}</p>
    </div>
  )
}
