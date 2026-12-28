import { REPO_URL } from '@/components/landing/links'

import { Mark } from './Logo'

const EXPLORE = [
  ['What it does', '#jobs'],
  ['How it works', '#how'],
  ['Control', '#control'],
  ['Under the hood', '#hood'],
]

const linkClass = 'whitespace-nowrap text-deep-muted hover:text-deep-foreground'
const headingClass = 'text-sm font-semibold text-deep-foreground'

/** The landing page footer, on deep teal: the product on the left, two short link columns on the right. */
export function SiteFooter() {
  return (
    <footer className="bg-deep text-deep-foreground">
      <div className="mx-auto max-w-6xl px-4 pt-14 pb-8 sm:px-6">
        <div className="flex flex-col gap-10 md:flex-row md:items-start md:justify-between">
          <div className="max-w-sm">
            <p className="flex items-center gap-3">
              <Mark onDark className="size-9" />
              <span className="font-display text-xl font-semibold tracking-tight">SupportOps</span>
            </p>
            <p className="mt-4 text-deep-muted">
              An AI agent that answers customers from your documents, checks orders and prepares
              refunds for your team to approve.
            </p>
          </div>
          <nav aria-label="Footer" className="flex gap-12 text-sm md:gap-20">
            <div>
              <p className={headingClass}>Explore</p>
              <ul className="mt-4 flex flex-col gap-3">
                {EXPLORE.map(([name, href]) => (
                  <li key={name}>
                    <a href={href} className={linkClass}>
                      {name}
                    </a>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <p className={headingClass}>Project</p>
              <ul className="mt-4 flex flex-col gap-3">
                <li>
                  <a href={REPO_URL} target="_blank" rel="noopener noreferrer" className={linkClass}>
                    GitHub
                  </a>
                </li>
              </ul>
            </div>
          </nav>
        </div>
        <div className="mt-12 flex flex-col gap-2 border-t border-deep-muted/25 pt-6 text-sm text-deep-muted sm:flex-row sm:justify-between">
          <p>© 2026 SupportOps</p>
          <p>
            Built by{' '}
            <a
              href="https://github.com/faizparvez"
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-deep-foreground underline-offset-4 hover:underline"
            >
              Faiz Parvez
            </a>
          </p>
        </div>
      </div>
    </footer>
  )
}
