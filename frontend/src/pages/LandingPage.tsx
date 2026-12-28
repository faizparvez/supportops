import { Control } from '@/components/landing/Control'
import { FinalCta } from '@/components/landing/FinalCta'
import { Hero } from '@/components/landing/Hero'
import { Jobs } from '@/components/landing/Jobs'
import { Problem } from '@/components/landing/Problem'
import { UnderTheHood } from '@/components/landing/UnderTheHood'
import { Workflow } from '@/components/landing/Workflow'
import { SiteFooter } from '@/components/site/SiteFooter'
import { SiteHeader } from '@/components/site/SiteHeader'
import { usePageMeta } from '@/hooks/usePageMeta'
import { SITE_DESCRIPTION, SITE_TITLE } from '@/lib/siteMeta'

export const LANDING_TITLE = SITE_TITLE
export const LANDING_DESCRIPTION = SITE_DESCRIPTION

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

      <SiteFooter />
    </div>
  )
}
