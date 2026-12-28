import { Check, Clock, FileText, PenLine, Search, Ticket, X, type LucideIcon } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

const QUESTION = 'The sneakers are too small. Can I get a refund?'

const BY_HAND: { title: string; line: string; icon: LucideIcon }[] = [
  { title: 'Open the order system', line: 'Find the order and the delivery date', icon: Search },
  { title: 'Check the return policy', line: 'returns-policy-FINAL-v2.pdf, or the older one?', icon: FileText },
  { title: 'Write the reply', line: 'Again, in slightly different words', icon: PenLine },
  { title: 'Update the ticket', line: 'So the next person knows what happened', icon: Ticket },
]

const WITH_SUPPORTOPS: { title: string; line: string; waiting?: boolean }[] = [
  { title: 'Finds the order', line: 'VO-10023, delivered' },
  { title: 'Checks five refund rules', line: 'All five passed' },
  { title: 'Tells the customer', line: 'Your request is with our team for review' },
  { title: 'You approve or reject', line: 'Nothing is refunded before that', waiting: true },
]

const STEP_MS = 500

/** True when the steps should simply all be shown: reduced motion, or no way to detect scrolling. */
function showAtOnce() {
  return (
    typeof IntersectionObserver === 'undefined' ||
    (typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
  )
}

/**
 * Reveals the right-hand steps one by one, once, when the panel scrolls into view. Only opacity
 * changes, so nothing moves. Returns how many steps are lit and the ref for the panel.
 */
function useStepReveal(total: number) {
  const ref = useRef<HTMLDivElement>(null)
  const [lit, setLit] = useState(() => (showAtOnce() ? total : 0))

  useEffect(() => {
    const el = ref.current
    if (!el || showAtOnce()) return
    let timer: ReturnType<typeof setInterval> | undefined
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((e) => e.isIntersecting)) return
        observer.disconnect()
        let n = 0
        timer = setInterval(() => {
          n += 1
          setLit(n)
          if (n >= total) clearInterval(timer)
        }, STEP_MS)
      },
      { threshold: 0.35 },
    )
    observer.observe(el)
    return () => {
      observer.disconnect()
      clearInterval(timer)
    }
  }, [total])

  return { ref, lit }
}

/**
 * The same refund request done by hand and with SupportOps, side by side. It shows the problem
 * as four tools versus one flow, in words and pictures, with no statistics.
 */
export function Problem() {
  const { ref, lit } = useStepReveal(WITH_SUPPORTOPS.length)

  return (
    <section id="problem" aria-labelledby="problem-title" className="scroll-mt-16 bg-mint">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 md:py-28">
        <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between md:gap-12">
          <h2
            id="problem-title"
            className="max-w-3xl font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance text-deep md:text-5xl"
          >
            Support teams answer the same questions all day.
          </h2>
          <p className="max-w-sm text-lg text-muted-foreground md:pb-1">
            One simple request can take four tools. Here is the same refund, by hand and with SupportOps.
          </p>
        </div>

        <div
          ref={ref}
          className="mt-12 grid overflow-hidden rounded-3xl border border-deep/15 shadow-xl shadow-deep/10 lg:grid-cols-2"
        >
          <div className="bg-white p-8 lg:p-10">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-muted-foreground">
              <X aria-hidden="true" className="size-4" />
              By hand today
            </h3>
            <p className="mt-5 w-fit max-w-full rounded-2xl bg-muted px-5 py-4 text-deep">{QUESTION}</p>
            <ol className="mt-8 flex flex-col">
              {BY_HAND.map(({ title, line, icon: Icon }, i) => (
                <li key={title} className="relative flex gap-5 pb-6 last:pb-0">
                  <span className="relative z-10 grid size-10 shrink-0 place-items-center rounded-xl border border-deep/15 bg-white text-muted-foreground">
                    <Icon aria-hidden="true" className="size-5" />
                  </span>
                  {i < BY_HAND.length - 1 && (
                    <span aria-hidden="true" className="absolute top-10 bottom-0 left-5 -translate-x-1/2 border-l border-dashed border-deep/30" />
                  )}
                  <span>
                    <span className="block text-lg leading-tight text-deep">{title}</span>
                    <span className="mt-0.5 block text-sm text-muted-foreground">{line}</span>
                  </span>
                </li>
              ))}
            </ol>
          </div>

          <div className="bg-deep p-8 text-deep-foreground lg:p-10">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-deep-accent">
              <Check aria-hidden="true" className="size-4" />
              With SupportOps
            </h3>
            <p className="mt-5 w-fit max-w-full rounded-2xl bg-white/10 px-5 py-4">{QUESTION}</p>
            <ol className="mt-8 flex flex-col">
              {WITH_SUPPORTOPS.map(({ title, line, waiting }, i) => (
                <li
                  key={title}
                  className={`relative flex gap-5 pb-6 transition-opacity duration-500 last:pb-0 ${i < lit ? 'opacity-100' : 'opacity-30'}`}
                >
                  <span
                    className={`relative z-10 grid size-10 shrink-0 place-items-center rounded-xl ${waiting ? 'bg-deep-amber text-warning' : 'bg-deep-accent text-deep'}`}
                  >
                    {waiting ? (
                      <Clock aria-hidden="true" className="size-5" />
                    ) : (
                      <Check aria-hidden="true" className="size-5" />
                    )}
                  </span>
                  {i < WITH_SUPPORTOPS.length - 1 && (
                    <span aria-hidden="true" className="absolute top-10 bottom-0 left-5 w-px -translate-x-1/2 bg-deep-muted/50" />
                  )}
                  <span>
                    <span className="block text-lg leading-tight">{title}</span>
                    <span className="mt-0.5 block text-sm text-deep-muted">{line}</span>
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </div>

        <p className="mx-auto mt-14 max-w-3xl text-center font-display text-2xl leading-tight font-semibold text-balance text-deep md:text-3xl">
          SupportOps takes the repeat questions and the routine steps.{' '}
          <span className="text-primary">Your team keeps the decisions.</span>
        </p>
      </div>
    </section>
  )
}
