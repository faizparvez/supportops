import { type FormEvent, useEffect, useRef, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'

import { tryAsAdmin } from '@/api/auth'
import {
  type ChatEvent,
  ConversationStateError,
  createConversation,
  getConversation,
  listConversations,
  type SavedMessage,
  sendMessage,
} from '@/api/chat'
import { UnauthorizedError } from '@/api/client'
import type { Citation } from '@/components/chat/CitationChip'
import { MessageBubble, type Turn } from '@/components/chat/MessageBubble'
import { SessionExpired } from '@/components/SessionExpired'
import { SignedInPage } from '@/components/SignedInPage'
import { Button } from '@/components/ui/button'
import { useConversationPoll } from '@/hooks/useConversationPoll'
import { CHAT_BUDGET_MESSAGE, chatErrorMessage } from '@/lib/errors'

/** The server's CHAT_MAX_MESSAGE_CHARS default; the server checks it again (R39). */
const MAX_MESSAGE_CHARS = 1000

export default function ChatPage() {
  return (
    <SignedInPage role="customer" title="Ask a question">
      {(user) => <Chat canReviewAsAdmin={user.is_demo} />}
    </SignedInPage>
  )
}

/** Apply one stream event to the turn it belongs to. */
function applyEvent(turn: Turn, event: ChatEvent): Turn {
  switch (event.type) {
    case 'token':
      return { ...turn, text: turn.text + event.text }
    case 'citation': {
      const { label, chunk_id, document_id, title, excerpt } = event
      const citation = { label, chunk_id, document_id, title, excerpt }
      return { ...turn, citations: [...turn.citations, citation] }
    }
    case 'replace':
      // The citation check failed after streaming: the server's text replaces ours (R34).
      return { ...turn, text: event.text }
    case 'suggestions':
      return { ...turn, suggestions: event.items, humanOffer: event.human_offer }
    case 'tool_call':
      return turn // tool progress isn't shown; the answer text says what happened
    case 'awaiting_approval':
      // The turn ends here; the page switches to its "awaiting review" state (R34).
      return { ...turn, status: 'done' }
    case 'done':
      return { ...turn, status: 'done', abstained: event.abstained }
    case 'error':
      // The budget can run out between the route's check and the model call (a race).
      return {
        ...turn,
        status: 'error',
        errorMessage:
          event.code === 'budget_exhausted' ? CHAT_BUDGET_MESSAGE : chatErrorMessage(event),
      }
  }
}

/** A conversation the page is showing: its id and the starter questions for an empty chat. */
interface Opened {
  id: string
  starter_questions: string[]
}

/** The statuses R35 reopens: everything but `closed`. */
const OPEN_STATUSES = new Set(['active', 'awaiting_approval', 'escalated'])

function blankTurn(id: number, question: string): Turn {
  return {
    id,
    question,
    text: '',
    status: 'done',
    citations: [],
    suggestions: [],
    humanOffer: null,
    abstained: false,
    contactShown: false,
    errorMessage: null,
  }
}

/**
 * Saved rows as turns: each user message with the assistant message after it. An assistant
 * message with no question before it (a refund outcome) becomes a turn with an empty question.
 * Chips and suggestions are not saved, so a reloaded turn shows only the text and citations.
 */
function turnsFromMessages(messages: SavedMessage[], nextId: () => number): Turn[] {
  const turns: Turn[] = []
  let pending: string | null = null
  for (const message of messages) {
    if (message.role === 'user') {
      if (pending !== null) turns.push(blankTurn(nextId(), pending))
      pending = message.content
    } else if (message.role === 'assistant') {
      turns.push({
        ...blankTurn(nextId(), pending ?? ''),
        text: message.content,
        citations: message.citations as unknown as Citation[],
      })
      pending = null
    }
  }
  if (pending !== null) turns.push(blankTurn(nextId(), pending))
  return turns
}

function Chat({ canReviewAsAdmin }: { canReviewAsAdmin: boolean }) {
  const [conversation, setConversation] = useState<Opened | null>(null)
  const [status, setStatus] = useState('active')
  const [startError, setStartError] = useState<unknown>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const [expired, setExpired] = useState(false)
  const started = useRef(false)
  const nextId = useRef(1)

  // Once per page: StrictMode runs effects twice in development, and a second POST would leave
  // an empty conversation behind and count against the customer's cap.
  useEffect(() => {
    if (started.current) return
    started.current = true
    void (async () => {
      try {
        // R35: reopen the newest conversation that isn't closed; create one only if none is.
        const open = (await listConversations()).find((c) => OPEN_STATUSES.has(c.status))
        if (open) {
          const saved = await getConversation(open.id)
          setTurns(turnsFromMessages(saved.messages, () => nextId.current++))
          setStatus(saved.status)
          setConversation({ id: saved.id, starter_questions: saved.starter_questions })
        } else {
          const created = await createConversation()
          setConversation({ id: created.id, starter_questions: created.starter_questions })
        }
      } catch (error) {
        setStartError(error)
      }
    })()
  }, [])

  const navigate = useNavigate()
  const queryClient = useQueryClient()
  // "Try as admin" from a customer session keeps this customer's claim, so the queue shows
  // only this demo visitor's refunds (spec 06, R30).
  const reviewAsAdmin = useMutation({
    mutationFn: tryAsAdmin,
    onSuccess: () => {
      queryClient.clear()
      void navigate('/app/admin')
    },
  })

  const awaiting = status === 'awaiting_approval'
  // The messages table is the truth: when the admin has decided, show what it holds.
  const polled = useConversationPoll(conversation?.id ?? null, awaiting)
  useEffect(() => {
    const latest = polled.conversation
    if (!latest || latest.status === 'awaiting_approval') return
    setTurns(turnsFromMessages(latest.messages, () => nextId.current++))
    setStatus(latest.status)
  }, [polled.conversation])
  useEffect(() => {
    if (polled.error instanceof UnauthorizedError) setExpired(true)
  }, [polled.error])

  const streaming = turns.some((turn) => turn.status === 'streaming')

  function update(id: number, change: (turn: Turn) => Turn) {
    setTurns((all) => all.map((turn) => (turn.id === id ? change(turn) : turn)))
  }

  async function send(question: string, replacing?: number) {
    if (!conversation || streaming || awaiting) return
    const id = nextId.current++
    const turn: Turn = { ...blankTurn(id, question), status: 'streaming' }
    setTurns((all) => [...all.filter((t) => t.id !== replacing), turn])
    try {
      await sendMessage(conversation.id, question, (event) => {
        if (event.type === 'awaiting_approval') setStatus('awaiting_approval')
        update(id, (t) => applyEvent(t, event))
      })
      // A stream that closed without `done` or `error` was cut off.
      update(id, (t) =>
        t.status === 'streaming' ? { ...t, status: 'error', errorMessage: chatErrorMessage(null) } : t,
      )
    } catch (error) {
      if (error instanceof UnauthorizedError) setExpired(true)
      // The server already holds this conversation for review: show that state, not an error.
      if (error instanceof ConversationStateError && error.code === 'awaiting_approval') {
        setStatus('awaiting_approval')
        setTurns((all) => all.filter((t) => t.id !== id))
        return
      }
      update(id, (t) => ({ ...t, status: 'error', errorMessage: chatErrorMessage(error) }))
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const question = draft.trim()
    if (!question) return
    setDraft('')
    void send(question)
  }

  if (expired || startError instanceof UnauthorizedError) return <SessionExpired />
  if (startError) {
    return (
      <p role="alert" className="rounded-lg border p-3 text-sm text-destructive">
        {chatErrorMessage(startError)}
      </p>
    )
  }
  if (!conversation) return <p className="text-sm text-muted-foreground">Loading…</p>

  const last = turns.at(-1)
  const suggestions =
    awaiting
      ? []
      : turns.length === 0
      ? conversation.starter_questions
      : last?.status === 'done'
        ? last.suggestions
        : []

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between gap-4">
        <Link to="/app/orders" className="text-sm text-muted-foreground underline">
          Back to my orders
        </Link>
        {canReviewAsAdmin && (
          <Button
            variant="outline"
            size="sm"
            disabled={reviewAsAdmin.isPending}
            onClick={() => reviewAsAdmin.mutate()}
          >
            Review as admin
          </Button>
        )}
      </div>
      {turns.map((turn) => (
        <MessageBubble
          key={turn.id}
          turn={turn}
          onTalkToPerson={() => update(turn.id, (t) => ({ ...t, contactShown: true }))}
          onRetry={() => void send(turn.question, turn.id)}
        />
      ))}
      {awaiting && (
        <p role="status" className="rounded-lg border bg-muted p-3 text-sm">
          Awaiting review
          <span className="block text-xs text-muted-foreground">
            A team member is checking your refund. This page updates when they decide.
          </span>
        </p>
      )}
      {suggestions.length > 0 && (
        <div className="flex flex-wrap gap-2" aria-label="Suggested questions">
          {suggestions.map((question) => (
            <Button
              key={question}
              variant="outline"
              size="sm"
              disabled={streaming}
              onClick={() => void send(question)}
            >
              {question}
            </Button>
          ))}
        </div>
      )}
      <form onSubmit={submit} className="flex gap-2">
        <input
          aria-label="Your question"
          className="flex-1 rounded-lg border px-3 py-2 text-sm disabled:opacity-50"
          value={draft}
          maxLength={MAX_MESSAGE_CHARS}
          disabled={streaming || awaiting}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Ask about returns, delivery, sizing…"
        />
        <Button type="submit" disabled={streaming || awaiting || !draft.trim()}>
          Send
        </Button>
      </form>
    </div>
  )
}
