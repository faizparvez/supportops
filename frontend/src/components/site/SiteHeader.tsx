import { Link } from 'react-router'

import { Button } from '@/components/ui/button'

import { Mark } from './Logo'

/**
 * The header of every public page (the landing page and the login page). `minimal` drops the
 * section links, which only make sense on the landing page.
 */
export function SiteHeader({ minimal = false }: { minimal?: boolean }) {
  return (
    <header className="sticky top-0 z-30 border-b bg-background/95 backdrop-blur-sm">
      <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
        <Link to="/app" className="flex items-center gap-2.5 rounded-md focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none">
          <Mark />
          <span className="font-display text-xl font-semibold tracking-tight">SupportOps</span>
        </Link>
        {!minimal && (
          <nav aria-label="Page sections" className="hidden items-center gap-7 text-sm font-medium md:flex">
            <a href="#jobs" className="text-muted-foreground hover:text-foreground">
              What it does
            </a>
            <a href="#how" className="text-muted-foreground hover:text-foreground">
              How it works
            </a>
            <a href="#control" className="text-muted-foreground hover:text-foreground">
              Control
            </a>
            <a href="#hood" className="text-muted-foreground hover:text-foreground">
              Under the hood
            </a>
          </nav>
        )}
        {minimal ? (
          <Link to="/app" className="text-sm font-medium text-muted-foreground hover:text-foreground">
            Back to overview
          </Link>
        ) : (
          <Button asChild size="lg">
            <Link to="/app/login">Try the live demo</Link>
          </Button>
        )}
      </div>
    </header>
  )
}
