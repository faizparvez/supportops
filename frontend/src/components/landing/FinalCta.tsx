import { ArrowRight } from 'lucide-react'
import { Link } from 'react-router'

import { Button } from '@/components/ui/button'

const TASKS = [
  ['Ask a policy question', 'Type "How long do I have to return something?" and open the source it cites.'],
  ['Ask about an order', 'Type "Where is order VO-10029?" The agent reads your copy of the sample orders.'],
  [
    'Request a refund, then approve it',
    'Ask for a refund on VO-10023 with a reason. Then click Review as admin in the chat, approve it, and go back to see the reply.',
  ],
]

/** The last push: three guided tasks, the demo button and the plain note on what this is. */
export function FinalCta() {
  return (
    <section aria-labelledby="cta-title" className="bg-mint">
      <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6 md:py-28">
        <h2 id="cta-title" className="max-w-3xl font-display text-4xl leading-[1.08] font-semibold tracking-tight text-balance text-deep md:text-5xl">
          Try it as a customer, then as the admin
        </h2>
        <ol className="mt-10 grid gap-8 md:grid-cols-3">
          {TASKS.map(([title, text], i) => (
            <li key={title} className="border-t-2 border-deep pt-4">
              <p className="text-sm font-semibold text-primary tabular-nums">Task {i + 1}</p>
              <p className="mt-1 font-display text-xl font-semibold text-deep">{title}</p>
              <p className="mt-1 text-muted-foreground">{text}</p>
            </li>
          ))}
        </ol>
        <div className="mt-12 flex flex-wrap items-center gap-5">
          <Button asChild size="lg" className="h-12 px-6 text-base">
            <Link to="/app/login">
              Try the live demo
              <ArrowRight aria-hidden="true" />
            </Link>
          </Button>
          <p className="max-w-xl text-sm text-muted-foreground">
            This is a portfolio demo. Veloura Outfitters is a fictional store, and refunds are mock:
            no real money moves. The demo has a daily AI budget and says so when it runs out.
          </p>
        </div>
      </div>
    </section>
  )
}
