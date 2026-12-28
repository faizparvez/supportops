import { ChevronDown } from 'lucide-react'
import { useEffect, useState } from 'react'

import { FlowDiagram } from './FlowDiagram'
import { Reveal } from './Reveal'

// Numbers copied from README.md, "Results". The plain meaning is worded from how eval/metrics.py
// computes each one. Update both together.
const RESULTS = [
  ['0.966', 'recall@5', 'The right passages were in the top 5 results for 96.6% of questions. 29 golden questions, a small set.'],
  ['24 of 24', 'Action scenarios', 'Tools, refunds and approvals. A scripted model stands in for the LLM; the graph, refund policy and database are real.'],
  ['0 in 261', 'Cross-tenant leaks', "Automated probes for one company reaching another's data."],
  ['1807', 'Tests passing', "In the project's test suite."],
]

const STACK = [
  'Python 3.13',
  'FastAPI',
  'LangGraph',
  'Postgres + pgvector (Neon)',
  'React + TypeScript',
  'Groq models, Gemini fallback',
  'bge-small embeddings',
  'Azure VM, Docker, Caddy',
]

const ENFORCED = [
  ['Refund approval', 'The refund step re-reads the approval from the database and refuses anything not approved.'],
  ['Data separation', 'Row-level security in Postgres keeps each company to its own rows.'],
]

const WIDE = '(min-width: 768px)'

/** True from the medium breakpoint up. Starts true when matchMedia is missing, so nothing hides. */
function useIsWide() {
  const [wide, setWide] = useState(() => typeof window.matchMedia !== 'function' || window.matchMedia(WIDE).matches)
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return
    const query = window.matchMedia(WIDE)
    const update = () => setWide(query.matches)
    update()
    query.addEventListener('change', update)
    return () => query.removeEventListener('change', update)
  }, [])
  return wide
}

/** One compact section for engineers: the flow, the measured results with caveats, the stack. */
export function UnderTheHood() {
  // The details are always open from the medium breakpoint up. On phones they start closed.
  const wide = useIsWide()
  const [phoneOpen, setPhoneOpen] = useState(false)

  return (
    <section id="hood" aria-labelledby="hood-title" className="scroll-mt-16 bg-muted">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 md:py-24">
        <Reveal>
          <h2 id="hood-title" className="font-display text-4xl leading-[1.08] font-semibold tracking-tight text-deep md:text-5xl">
            Under the hood
          </h2>
          <p className="mt-3 max-w-xl text-muted-foreground">
            For engineers. Every message is sorted first, the sorting picks a route, and each
            route's rules are code.
          </p>
        </Reveal>

        <div className="mt-10 rounded-2xl border border-deep/25 bg-card p-4 shadow-md shadow-deep/5 sm:p-6">
          <FlowDiagram />
        </div>

        <details
          open={wide || phoneOpen}
          onToggle={(e) => {
            if (!wide) setPhoneOpen(e.currentTarget.open)
          }}
          className="group mt-6 md:mt-0"
        >
          <summary className="flex w-fit cursor-pointer list-none items-center gap-2 rounded-md border bg-card px-4 py-2.5 text-sm font-semibold marker:hidden md:hidden [&::-webkit-details-marker]:hidden">
            Show the details
            <ChevronDown aria-hidden="true" className="size-4 transition-transform group-open:rotate-180" />
          </summary>
        <div className="mt-10 grid gap-12 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] lg:gap-16">
          <div>
            <h3 className="font-display text-2xl font-semibold text-deep">Measured, with the caveats</h3>
            <p className="mt-1 text-sm text-muted-foreground">
              From the eval harness and test suite. These numbers do not measure how well the live
              models word their answers.
            </p>
            <dl className="mt-4 divide-y border-y">
              {RESULTS.map(([value, name, meaning]) => (
                <div key={name} className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-4 py-3">
                  <dd className="font-display text-2xl font-semibold tabular-nums">{value}</dd>
                  <div>
                    <dt className="text-sm font-semibold">{name}</dt>
                    <dd className="text-sm text-muted-foreground">{meaning}</dd>
                  </div>
                </div>
              ))}
            </dl>
          </div>

          <div className="flex flex-col gap-10">
            <div>
              <h3 className="font-display text-2xl font-semibold text-deep">How the rules are enforced</h3>
              <dl className="mt-3 flex flex-col gap-3 text-sm">
                {ENFORCED.map(([name, how]) => (
                  <div key={name}>
                    <dt className="font-semibold">{name}</dt>
                    <dd className="text-muted-foreground">{how}</dd>
                  </div>
                ))}
              </dl>
            </div>
            <div>
              <h3 className="font-display text-2xl font-semibold text-deep">Built with</h3>
              <ul className="mt-3 flex flex-wrap gap-2">
                {STACK.map((item) => (
                  <li key={item} className="rounded-md border border-deep/25 bg-card px-2.5 py-1 text-sm">
                    {item}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
        </details>
      </div>
    </section>
  )
}
