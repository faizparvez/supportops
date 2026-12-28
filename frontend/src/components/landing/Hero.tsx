import { ArrowRight } from 'lucide-react'
import type { CSSProperties } from 'react'
import { Link } from 'react-router'

import { Button } from '@/components/ui/button'

import { InboxReplay } from './InboxReplay'

/** Position in the entrance sequence; the CSS multiplies it by 80ms. */
const rise = (i: number) => ({ '--i': i }) as CSSProperties

/** The first screen, on deep teal: what it is, two ways forward, and the inbox as the product. */
export function Hero() {
  return (
    <section
      aria-labelledby="hero-title"
      className="flex min-h-[calc(100svh-4rem)] items-center bg-deep text-deep-foreground"
    >
      <div className="mx-auto grid w-full max-w-6xl items-center gap-12 px-4 py-12 sm:px-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-14">
        <div>
          <h1
            id="hero-title"
            style={rise(0)}
            className="hero-rise font-display text-5xl leading-[1.04] font-semibold tracking-tight text-balance md:text-6xl"
          >
            An AI agent that handles your customer support.
          </h1>
          <p style={rise(1)} className="hero-rise mt-6 max-w-lg text-lg leading-relaxed text-deep-muted">
            SupportOps answers your customers from your own documents, checks their orders and
            prepares refunds. Your team steps in only when a decision needs a person.
          </p>
          <div style={rise(2)} className="hero-rise mt-8 flex flex-wrap gap-3">
            <Button
              asChild
              size="lg"
              className="group h-12 bg-deep-foreground px-6 text-base font-semibold text-deep hover:bg-white"
            >
              <Link to="/app/login">
                Try the live demo
                <ArrowRight aria-hidden="true" className="transition-transform group-hover:translate-x-[3px] motion-reduce:transition-none" />
              </Link>
            </Button>
            <Button
              asChild
              size="lg"
              variant="outline"
              className="h-12 border-deep-muted/50 bg-transparent px-6 text-base text-deep-foreground hover:bg-white/10 hover:text-deep-foreground"
            >
              <a href="#how">See how it works</a>
            </Button>
          </div>
          <p style={rise(3)} className="hero-rise mt-4 text-sm text-deep-muted">
            Portfolio demo with a fictional store. Refunds are mock.
          </p>
        </div>
        <div style={rise(4)} className="hero-rise lg:w-[90%] lg:justify-self-end">
          <InboxReplay />
        </div>
      </div>
    </section>
  )
}
