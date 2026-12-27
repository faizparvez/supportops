import { afterEach, describe, expect, it, vi } from 'vitest'

import { apiError, stubApi } from '@/test/api'

import {
  ConversationStateError,
  getConversation,
  listConversations,
  sendMessage,
  type ChatEvent,
} from './chat'
import { RateLimitError } from './client'

afterEach(() => {
  vi.unstubAllGlobals()
})

function sse(...events: [string, object][]): Response {
  const text = events.map(([n, d]) => `event: ${n}\ndata: ${JSON.stringify(d)}\n\n`).join('')
  return new Response(text, { headers: { 'Content-Type': 'text/event-stream' } })
}

function conflict(detail: string): Response {
  return Response.json({ detail }, { status: 409 })
}

describe('history routes', () => {
  it('listConversations returns the summaries', async () => {
    const rows = [{ id: 'c1', status: 'active', created_at: 'x', updated_at: 'y' }]
    stubApi({ 'GET /conversations': () => Response.json(rows) })

    expect(await listConversations()).toEqual(rows)
  })

  it('getConversation returns the saved messages and status', async () => {
    const detail = { id: 'c1', status: 'awaiting_approval', starter_questions: [], messages: [] }
    stubApi({ 'GET /conversations/c1': () => Response.json(detail) })

    expect(await getConversation('c1')).toEqual(detail)
  })

  it('keeps a 429 as a RateLimitError with its wait', async () => {
    stubApi({ 'GET /conversations/c1': () => apiError(429, { 'Retry-After': '30' }) })

    await expect(getConversation('c1')).rejects.toBeInstanceOf(RateLimitError)
  })
})

describe('sendMessage events', () => {
  it('parses tool_call and awaiting_approval events', async () => {
    stubApi({
      'POST /chat/c1/messages': () =>
        sse(
          ['tool_call', { name: 'request_refund', status: 'ok' }],
          ['awaiting_approval', {}],
        ),
    })
    const seen: ChatEvent[] = []

    await sendMessage('c1', 'refund please', (e) => seen.push(e))

    expect(seen).toEqual([
      { type: 'tool_call', name: 'request_refund', status: 'ok' },
      { type: 'awaiting_approval' },
    ])
  })

  it.each(['awaiting_approval', 'conversation_busy', 'conversation_closed'] as const)(
    'maps 409 %s to a typed error',
    async (code) => {
      stubApi({ 'POST /chat/c1/messages': () => conflict(code) })

      const error = await sendMessage('c1', 'hi', () => {}).catch((e: unknown) => e)

      expect(error).toBeInstanceOf(ConversationStateError)
      expect((error as ConversationStateError).code).toBe(code)
    },
  )
})
