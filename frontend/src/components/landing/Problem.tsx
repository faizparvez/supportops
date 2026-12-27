import { ArrowDown } from 'lucide-react'

const ASKS = [
  'Where is my order?',
  'Has my order shipped yet?',
  'When will my parcel arrive?',
  'Can I track my order?',
  'Where is my order?',
  'Is my parcel on its way?',
]

const FILES = [
  ['returns-policy-FINAL-v2.pdf', 'sm:-translate-y-1'],
  ['shipping rates.xlsx', 'sm:translate-y-2'],
  ['faq (old).docx', 'sm:-translate-y-2'],
  ['sizing notes.md', 'sm:translate-y-1'],
  ['holiday-hours.txt', 'sm:-translate-y-1'],
]

const STEPS = [
  'Open the order system',
  'Check the return policy',
  'Write the reply',
  'Update the ticket',
]

/**
 * Why support is slow, drawn instead of counted: no statistics, because the project has none.
 * One mint band with three differently shaped pieces, not three matching cards.
 */
export function Problem() {
  return (
    <section id="problem" aria-labelledby="problem-title" className="scroll-mt-16 bg-mint">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 md:py-28">
        <h2
          id="problem-title"
          className="max-w-3xl font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance text-deep md:text-5xl"
        >
          Support teams answer the same questions all day.
        </h2>

        {/* 1. The same question, again and again */}
        <div className="mt-14 grid items-center gap-8 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] md:gap-14">
          <div>
            <h3 className="font-display text-2xl font-semibold text-deep">The same question, asked again</h3>
            <p className="mt-2 max-w-sm text-muted-foreground">
              The same few questions keep coming back, in different words.
            </p>
          </div>
          <ul aria-label="Examples of repeated questions" className="font-display text-2xl leading-tight font-medium text-deep sm:text-3xl">
            {ASKS.map((ask, i) => (
              <li
                key={i}
                style={{ opacity: 1 - i * 0.15 }}
                className="border-b border-deep/10 py-2 last:border-b-0"
              >
                {ask}
              </li>
            ))}
          </ul>
        </div>

        <div className="mt-16 grid gap-12 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] md:gap-16">
          {/* 2. The answer lives in a file somewhere */}
          <div>
            <h3 className="font-display text-2xl font-semibold text-deep">The answer is in a file somewhere</h3>
            <p className="mt-2 max-w-md text-muted-foreground">
              Policies live in documents, and nobody is sure which one is current.
            </p>
            <ul aria-label="Examples of scattered files" className="mt-6 flex flex-wrap gap-3 pb-2">
              {FILES.map(([name, shift]) => (
                <li
                  key={name}
                  className={`rounded-md border border-deep/15 bg-white px-3 py-2 font-mono text-sm text-deep shadow-xs ${shift}`}
                >
                  {name}
                </li>
              ))}
            </ul>
          </div>

          {/* 3. A simple request that takes four tools */}
          <div>
            <h3 className="font-display text-2xl font-semibold text-deep">One simple request, four tools</h3>
            <p className="mt-2 text-muted-foreground">A refund request, done by hand:</p>
            <ol className="mt-5">
              {STEPS.map((step, i) => (
                <li key={step}>
                  <p className="flex items-center gap-3 text-deep">
                    <span className="grid size-7 shrink-0 place-items-center rounded-full bg-deep text-sm font-semibold text-deep-foreground tabular-nums">
                      {i + 1}
                    </span>
                    {step}
                  </p>
                  {i < STEPS.length - 1 && (
                    <ArrowDown aria-hidden="true" className="my-1 ml-1.5 size-4 text-primary" />
                  )}
                </li>
              ))}
            </ol>
          </div>
        </div>

        <p className="mt-16 max-w-2xl border-t border-deep/15 pt-6 font-display text-2xl font-medium text-deep">
          SupportOps takes the repeat questions and the routine steps. Your team keeps the
          decisions.
        </p>
      </div>
    </section>
  )
}
