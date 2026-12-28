import { Reveal } from './Reveal'

const RULES = [
  'No refund happens until you approve it.',
  "Each company's data stays separate from every other company's.",
  "When your documents don't have the answer, it says so and offers a person.",
]

/** The three promises, on deep teal, one plain sentence each. */
export function Control() {
  return (
    <section id="control" aria-labelledby="control-title" className="scroll-mt-16 bg-deep text-deep-foreground">
      <div className="mx-auto grid max-w-6xl gap-10 px-4 py-20 sm:px-6 md:py-28 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] lg:gap-20">
        <Reveal>
          <h2 id="control-title" className="font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance md:text-5xl">
            You stay in control
          </h2>
          <p className="mt-4 text-deep-muted">
            These rules are enforced in code. They are not left to the AI.
          </p>
        </Reveal>
        <ol className="divide-y divide-deep-muted/25 border-y border-deep-muted/25">
          {RULES.map((rule, i) => (
            <Reveal as="li" key={rule} delay={i * 80} className="flex gap-5 py-6">
              <span aria-hidden="true" className="font-display text-3xl leading-tight font-semibold text-deep-accent tabular-nums">
                {i + 1}
              </span>
              <p className="font-display text-2xl leading-snug font-medium text-balance md:text-3xl">{rule}</p>
            </Reveal>
          ))}
        </ol>
      </div>
    </section>
  )
}
