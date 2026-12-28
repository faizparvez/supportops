/**
 * The customer chat. Mirrors backend/src/supportops/api/chat.py and chat/events.py.
 *
 * A message is answered as a Server-Sent Events stream over a POST. EventSource can't send a
 * POST or a CSRF header, so the body is read with fetch and parsed by createSseParser.
 */

import { createSseParser } from '@/lib/sse'

import { ApiError, apiGet, apiPost, csrfToken, UnauthorizedError } from './client'

export interface StartedConversation {
  id: string
  starter_questions: string[]
}

/** Start a conversation; the server takes the tenant and customer from the session. */
export const createConversation = () => apiPost<StartedConversation>('/conversations')

export interface ConversationSummary {
  id: string
  status: string
  created_at: string
  updated_at: string
}

/** A tool the assistant ran and how it ended. Nothing else about the call reaches the client. */
export interface Step {
  name: string
  status: string
}

export interface SavedMessage {
  id: string
  role: string
  content: string
  citations: Record<string, unknown>[]
  created_at: string
  steps: Step[]
}

export interface ConversationDetail {
  id: string
  status: string
  starter_questions: string[]
  messages: SavedMessage[]
}

/** The customer's conversations, newest first, so the page can reopen one after a reload. */
export const listConversations = () => apiGet<ConversationSummary[]>('/conversations')

/** One conversation with its saved messages. Reads the messages table, so polling is cheap. */
export const getConversation = (id: string) =>
  apiGet<ConversationDetail>(`/conversations/${encodeURIComponent(id)}`)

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
  | { type: 'intent'; intent: string }
  | { type: 'tool_call'; name: string; status: 'ok' | 'error' | 'refused' }
  | { type: 'awaiting_approval' }
  | { type: 'error'; code: string; message: string }

const EVENT_TYPES = new Set([
  'token',
  'citation',
  'replace',
  'suggestions',
  'intent',
  'tool_call',
  'awaiting_approval',
  'done',
  'error',
])

export type ConversationStateCode = 'awaiting_approval' | 'conversation_busy' | 'conversation_closed'

/** A 409 before the stream started: the conversation can't take a message right now. */
export class ConversationStateError extends ApiError {
  readonly code: ConversationStateCode

  constructor(code: ConversationStateCode) {
    super(409)
    this.code = code
  }
}

async function conflictError(response: Response): Promise<ApiError> {
  let detail: unknown
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail
  } catch {
    detail = undefined
  }
  if (
    detail === 'awaiting_approval' ||
    detail === 'conversation_busy' ||
    detail === 'conversation_closed'
  ) {
    return new ConversationStateError(detail)
  }
  return new ApiError(409)
}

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
  if (response.status === 409) throw await conflictError(response)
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
