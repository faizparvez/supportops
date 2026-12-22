import { type FormEvent, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'

import { type ChatEvent, createConversation, sendMessage, type StartedConversation } from '@/api/chat'
import { UnauthorizedError } from '@/api/client'
import { MessageBubble, type Turn } from '@/components/chat/MessageBubble'
import { SessionExpired } from '@/components/SessionExpired'
import { SignedInPage } from '@/components/SignedInPage'
import { Button } from '@/components/ui/button'
import { CHAT_BUDGET_MESSAGE, chatErrorMessage } from '@/lib/errors'

/** The server's CHAT_MAX_MESSAGE_CHARS default; the server checks it again (R39). */
const MAX_MESSAGE_CHARS = 1000

export default function ChatPage() {
  return (
    <SignedInPage role="customer" title="Ask a question">
      {() => <Chat />}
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

function Chat() {
  const [conversation, setConversation] = useState<StartedConversation | null>(null)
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
    createConversation().then(setConversation, setStartError)
  }, [])

  const streaming = turns.some((turn) => turn.status === 'streaming')

  function update(id: number, change: (turn: Turn) => Turn) {
    setTurns((all) => all.map((turn) => (turn.id === id ? change(turn) : turn)))
  }

  async function send(question: string, replacing?: number) {
    if (!conversation || streaming) return
    const id = nextId.current++
    const turn: Turn = {
      id,
      question,
      text: '',
      status: 'streaming',
      citations: [],
      suggestions: [],
      humanOffer: null,
      abstained: false,
      contactShown: false,
      errorMessage: null,
    }
    setTurns((all) => [...all.filter((t) => t.id !== replacing), turn])
    try {
      await sendMessage(conversation.id, question, (event) => update(id, (t) => applyEvent(t, event)))
      // A stream that closed without `done` or `error` was cut off.
      update(id, (t) =>
        t.status === 'streaming' ? { ...t, status: 'error', errorMessage: chatErrorMessage(null) } : t,
      )
    } catch (error) {
      if (error instanceof UnauthorizedError) setExpired(true)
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
    turns.length === 0
      ? conversation.starter_questions
      : last?.status === 'done'
        ? last.suggestions
        : []

  return (
    <div className="flex flex-col gap-4">
      <Link to="/app/orders" className="text-sm text-muted-foreground underline">
        Back to my orders
      </Link>
      {turns.map((turn) => (
        <MessageBubble
          key={turn.id}
          turn={turn}
          onTalkToPerson={() => update(turn.id, (t) => ({ ...t, contactShown: true }))}
          onRetry={() => void send(turn.question, turn.id)}
        />
      ))}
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
          disabled={streaming}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Ask about returns, delivery, sizing…"
        />
        <Button type="submit" disabled={streaming || !draft.trim()}>
          Send
        </Button>
      </form>
    </div>
  )
}
