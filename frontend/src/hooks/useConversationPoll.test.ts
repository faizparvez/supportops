import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { getConversation } from '@/api/chat'
import { RateLimitError } from '@/api/client'

import { useConversationPoll } from './useConversationPoll'

vi.mock('@/api/chat', () => ({ getConversation: vi.fn() }))

const detail = (status: string) => ({ id: 'c1', status, starter_questions: [], messages: [] })

beforeEach(() => {
  vi.useFakeTimers()
  vi.mocked(getConversation).mockReset()
  vi.mocked(getConversation).mockResolvedValue(detail('awaiting_approval'))
})

afterEach(() => {
  vi.useRealTimers()
})

/** Move the clock and let the awaited fetch settle. */
async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

describe('useConversationPoll', () => {
  it('polls every 4 seconds while enabled and returns the latest conversation', async () => {
    const { result } = renderHook(() => useConversationPoll('c1', true))

    await advance(3999)
    expect(getConversation).not.toHaveBeenCalled()
    await advance(1)
    expect(getConversation).toHaveBeenCalledTimes(1)
    await advance(4000)
    expect(getConversation).toHaveBeenCalledTimes(2)
    expect(result.current.conversation?.status).toBe('awaiting_approval')
  })

  it('slows to every 15 seconds after 3 minutes', async () => {
    renderHook(() => useConversationPoll('c1', true))

    await advance(180_000)
    const before = vi.mocked(getConversation).mock.calls.length
    await advance(15_000)
    expect(vi.mocked(getConversation).mock.calls.length - before).toBe(1)
  })

  it.each(['visibilitychange', 'focus'])('refetches at once on %s', async (name) => {
    renderHook(() => useConversationPoll('c1', true))

    await act(async () => {
      window.dispatchEvent(new Event(name))
      document.dispatchEvent(new Event(name))
    })

    expect(getConversation).toHaveBeenCalled()
  })

  it('does not poll when disabled and stops when it becomes disabled', async () => {
    const { rerender } = renderHook(({ on }) => useConversationPoll('c1', on), {
      initialProps: { on: false },
    })
    await advance(20_000)
    expect(getConversation).not.toHaveBeenCalled()

    rerender({ on: true })
    await advance(4000)
    expect(getConversation).toHaveBeenCalledTimes(1)

    rerender({ on: false })
    await advance(60_000)
    expect(getConversation).toHaveBeenCalledTimes(1)
  })

  it('keeps its timer after a 429', async () => {
    vi.mocked(getConversation).mockRejectedValueOnce(new RateLimitError(30))
    const { result } = renderHook(() => useConversationPoll('c1', true))

    await advance(4000)
    expect(result.current.error).toBeInstanceOf(RateLimitError)
    await advance(4000)

    expect(getConversation).toHaveBeenCalledTimes(2)
    expect(result.current.error).toBeNull()
  })
})
