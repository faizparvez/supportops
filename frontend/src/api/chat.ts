/**
 * The customer chat. Mirrors backend/src/supportops/api/chat.py and chat/events.py.
 *
 * A message is answered as a Server-Sent Events stream over a POST. EventSource can't send a
 * POST or a CSRF header, so the body is read with fetch and parsed by createSseParser.
 */

import { createSseParser } from '@/lib/sse'

import { ApiError, apiPost, csrfToken, UnauthorizedError } from './client'

export interface StartedConversation {
  id: string
  starter_questions: string[]
}

/** Start a conversation; the server takes the tenant and customer from the session. */
export const createConversation = () => apiPost<StartedConversation>('/conversations')

export interface HumanOffer {
  label: string
  contact: string
}

export type ChatEvent =
  | { type: 'token'; text: string }
  | {
      type: 'citation'
      label: number
      chunk_id: string
      document_id: string
      title: string
      excerpt: string
    }
  | { type: 'replace'; text: string; reason: string }
  | { type: 'suggestions'; items: string[]; human_offer: HumanOffer | null }
  | {
      type: 'done'
      message_id: string
      abstained: boolean
      reason: string | null
    }
  | { type: 'error'; code: string; message: string }

const EVENT_TYPES = new Set(['token', 'citation', 'replace', 'suggestions', 'done', 'error'])

/**
 * A 429 before the stream started: either this visitor sent too many messages, or the whole
 * demo's daily AI budget is used up. The two need different words, so `code` tells them apart.
 */
export class ChatLimitError extends ApiError {
  readonly retryAfterSeconds: number
  readonly code: 'budget_exhausted' | 'rate_limited'

  constructor(retryAfterSeconds: number, code: 'budget_exhausted' | 'rate_limited') {
    super(429)
    this.retryAfterSeconds = retryAfterSeconds
    this.code = code
  }
}

async function limitError(response: Response): Promise<ChatLimitError> {
  const retryAfter = Number(response.headers.get('Retry-After')) || 60
  let detail: unknown
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail
  } catch {
    detail = undefined
  }
  return new ChatLimitError(
    retryAfter,
    detail === 'budget_exhausted' ? 'budget_exhausted' : 'rate_limited',
  )
}

/**
 * Send one message and call `onEvent` for each event as it arrives. Resolves when the stream
 * ends. A refusal before the stream (401, 404, 422, 429, 503) throws instead.
 */
export async function sendMessage(
  conversationId: string,
  content: string,
  onEvent: (event: ChatEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const response = await fetch(`/chat/${conversationId}/messages`, {
    method: 'POST',
    headers: {
      'X-CSRF-Token': await csrfToken(),
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ content }),
    signal,
  })
  if (response.status === 401) throw new UnauthorizedError()
  if (response.status === 429) throw await limitError(response)
  if (!response.ok || !response.body) throw new ApiError(response.status)

  const feed = createSseParser((name, data) => {
    if (!EVENT_TYPES.has(name)) return
    onEvent({ type: name, ...(JSON.parse(data) as object) } as ChatEvent)
  })
  const reader = response.body.getReader()
  // stream: true keeps a multi-byte character that is split across chunks intact.
  const decoder = new TextDecoder()
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    feed(decoder.decode(value, { stream: true }))
  }
  feed(decoder.decode())
}
