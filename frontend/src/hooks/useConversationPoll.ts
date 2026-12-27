import { useEffect, useState } from 'react'

import { type ConversationDetail, getConversation } from '@/api/chat'

const FAST_MS = 4_000
const SLOW_MS = 15_000
/** After this long the customer has probably left, so poll less often. */
const FAST_FOR_MS = 3 * 60_000

/**
 * Poll one conversation while it waits for an admin's decision (R34).
 *
 * Why polling and not a push: the resume runs in another request (the admin's), so there is no
 * stream to this customer's tab. The route reads the `messages` table, so a poll is cheap.
 * A failed poll (a 429, a dropped connection) is reported in `error` but never stops the timer.
 */
export function useConversationPoll(conversationId: string | null, enabled: boolean) {
  const [conversation, setConversation] = useState<ConversationDetail | null>(null)
  const [error, setError] = useState<unknown>(null)

  useEffect(() => {
    if (!enabled || !conversationId) return
    const startedAt = Date.now()
    let timer: ReturnType<typeof setTimeout> | undefined
    let stopped = false
    // Each fetch gets a number; only the newest one may schedule the next, so an immediate
    // refetch on focus can't leave two timer chains running.
    let latest = 0

    function schedule() {
      const delay = Date.now() - startedAt >= FAST_FOR_MS ? SLOW_MS : FAST_MS
      timer = setTimeout(() => void poll(), delay)
    }

    async function poll() {
      clearTimeout(timer)
      const mine = ++latest
      try {
        const next = await getConversation(conversationId as string)
        if (stopped) return
        setConversation(next)
        setError(null)
      } catch (failure) {
        if (stopped) return
        setError(failure)
      }
      if (mine === latest && !stopped) schedule()
    }

    function refetchNow() {
      if (document.visibilityState === 'hidden') return
      void poll()
    }

    schedule()
    document.addEventListener('visibilitychange', refetchNow)
    window.addEventListener('focus', refetchNow)
    return () => {
      stopped = true
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', refetchNow)
      window.removeEventListener('focus', refetchNow)
    }
  }, [conversationId, enabled])

  return { conversation, error }
}
