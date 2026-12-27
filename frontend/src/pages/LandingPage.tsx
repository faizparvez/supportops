import { Control } from '@/components/landing/Control'
import { FinalCta } from '@/components/landing/FinalCta'
import { Hero } from '@/components/landing/Hero'
import { Jobs } from '@/components/landing/Jobs'
import { REPO_URL } from '@/components/landing/links'
import { Problem } from '@/components/landing/Problem'
import { UnderTheHood } from '@/components/landing/UnderTheHood'
import { Workflow } from '@/components/landing/Workflow'
import { SiteHeader } from '@/components/site/SiteHeader'
import { usePageMeta } from '@/hooks/usePageMeta'

export const LANDING_TITLE = 'SupportOps: an AI agent for customer support'
export const LANDING_DESCRIPTION =
  "A portfolio demo of an AI agent for customer support. It answers from your documents with sources, checks orders and prepares refunds, and your team approves what matters."

/**
 * The public front page at /app/, shown before login. It explains the agent in a minute: what
 * it does, how a message is handled and what it will not do. Its only action is the demo login.
 */
export default function LandingPage() {
  usePageMeta(LANDING_TITLE, LANDING_DESCRIPTION)

  return (
    <div className="min-h-screen bg-background">
      <SiteHeader />

      <main>
        <Hero />
        <Problem />
        <Jobs />
        <Workflow />
        <Control />
        <UnderTheHood />
        <FinalCta />
      </main>

      <footer className="border-t">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-6 text-sm text-muted-foreground sm:px-6">
          <p>SupportOps is a portfolio demo. Veloura Outfitters is a fictional store.</p>
          <a
            href={REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="hover:text-foreground"
          >
            Source on GitHub
          </a>
        </div>
      </footer>
    </div>
  )
}
