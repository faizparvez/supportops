import { act, fireEvent, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { UserInfo } from '@/api/auth'
import { stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const CUSTOMER: UserInfo = {
  role: 'customer',
  tenant_name: 'Veloura Outfitters',
  is_demo: true,
  expires_at: '2026-03-02T12:00:00Z',
  can_upload: false,
  can_return_to_customer: false,
}

const STARTERS = [
  'How long do I have to return an item?',
  'How long does delivery take?',
  'Do gift cards expire?',
]
const STARTED = { id: 'conv-1', starter_questions: STARTERS }
const SEND = 'POST /chat/conv-1/messages'
const ABSTAIN =
  "I couldn't find this in Veloura Outfitters' documents. Would you like me to connect you with a person?"

/** One SSE event as sse-starlette writes it. */
const event = (name: string, data: object) => `event: ${name}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`

/** A response body the test writes to piece by piece, as the network would deliver it. */
function controlledStream() {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
    },
  })
  const encoder = new TextEncoder()
  return {
    response: () => new Response(stream, { headers: { 'Content-Type': 'text/event-stream' } }),
    push: async (text: string) => {
      await act(async () => {
        controller.enqueue(encoder.encode(text))
        await new Promise((resolve) => setTimeout(resolve, 0))
      })
    },
    close: async () => {
      await act(async () => {
        controller.close()
        await new Promise((resolve) => setTimeout(resolve, 0))
      })
    },
  }
}

/** A whole stream in one response, split mid-line to prove the parser joins pieces. */
function streamOf(...events: string[]) {
  const body = events.join('')
  const middle = Math.floor(body.length / 2)
  const encoder = new TextEncoder()
  return new Response(
    new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(encoder.encode(body.slice(0, middle)))
        controller.enqueue(encoder.encode(body.slice(middle)))
        controller.close()
      },
    }),
    { headers: { 'Content-Type': 'text/event-stream' } },
  )
}

const signedIn = {
  'GET /auth/me': () => Response.json(CUSTOMER),
  'GET /conversations': () => Response.json([]),
  'POST /conversations': () => Response.json(STARTED, { status: 201 }),
}

const answered = (...tokens: string[]) =>
  streamOf(
    ...tokens.map((text) => event('token', { text })),
    event('citation', {
      label: 1,
      chunk_id: 'chunk-1',
      document_id: 'doc-1',
      title: 'Returns and refunds',
      excerpt: 'Returns are accepted within 30 days of delivery.',
    }),
    event('suggestions', { items: STARTERS, human_offer: null }),
    event('done', { message_id: 'msg-1', abstained: false, reason: null }),
  )

const input = () => screen.getByRole('textbox', { name: 'Your question' })

async function ask(question: string) {
  fireEvent.click(await screen.findByRole('button', { name: question }))
}

function sentBodies(): unknown[] {
  return vi
    .mocked(fetch)
    .mock.calls.filter(([url, init]) => String(url).startsWith('/chat/') && init?.method === 'POST')
    .map(([, init]) => JSON.parse(String(init?.body)))
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ChatPage', () => {
  it('creates one conversation, even under StrictMode, and shows the starter questions', async () => {
    const calls = stubApi(signedIn)
    renderApp('/app/chat', undefined, { strict: true })

    for (const question of STARTERS) {
      expect(await screen.findByRole('button', { name: question })).toBeInTheDocument()
    }
    expect(calls.filter((call) => call === 'POST /conversations')).toHaveLength(1)
  })

  it('streams tokens in order with a status, and shows chips only after done', async () => {
    const sse = controlledStream()
    stubApi({ ...signedIn, [SEND]: sse.response })
    renderApp('/app/chat')

    await ask(STARTERS[0])
    await waitFor(() => expect(sentBodies()).toEqual([{ content: STARTERS[0] }]))

    // The first event arrives split in the middle of its second line.
    await sse.push('event: token\r\ndata: {"text":"Returns are "}\r\n\r\nevent: tok')
    expect(await screen.findByText('Returns are')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Reading your message...')
    expect(input()).toBeDisabled()

    await sse.push('en\r\ndata: {"text":"within 30 days [1]."}\r\n\r\n')
    expect(screen.getByText('Returns are within 30 days [1].')).toBeInTheDocument()

    await sse.push(
      event('citation', {
        label: 1,
        chunk_id: 'chunk-1',
        document_id: 'doc-1',
        title: 'Returns and refunds',
        excerpt: 'Returns are accepted within 30 days of delivery.',
      }),
    )
    expect(screen.queryByRole('button', { name: /Returns and refunds/ })).not.toBeInTheDocument()

    await sse.push(event('suggestions', { items: STARTERS, human_offer: null }))
    await sse.push(event('done', { message_id: 'msg-1', abstained: false, reason: null }))
    await sse.close()

    const chip = await screen.findByRole('button', { name: /Returns and refunds/ })
    expect(chip).toHaveAccessibleDescription('Returns are accepted within 30 days of delivery.')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(input()).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Talk to a person' })).not.toBeInTheDocument()
  })

  it('shows the steps as they happen, with a live row that follows the intent', async () => {
    const sse = controlledStream()
    stubApi({ ...signedIn, [SEND]: sse.response })
    renderApp('/app/chat')

    await ask(STARTERS[0])
    expect(await screen.findByRole('status')).toHaveTextContent('Reading your message...')

    await sse.push(event('intent', { intent: 'order' }))
    expect(await screen.findByText('Understood: order question')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Checking your orders...')

    await sse.push(event('tool_call', { name: 'lookup_order', status: 'ok' }))
    expect(await screen.findByText('Looked up the order')).toBeInTheDocument()

    await sse.push(event('token', { text: 'It shipped.' }))
    await sse.push(event('done', { message_id: 'msg-1', abstained: false, reason: null }))
    await sse.close()

    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
    // The steps stay after the answer, in the order they happened.
    expect(screen.getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Understood: order question',
      'Looked up the order',
    ])
  })

  it('shows no step for the "other" intent', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        streamOf(
          event('intent', { intent: 'other' }),
          event('token', { text: 'Hello!' }),
          event('done', { message_id: 'msg-1', abstained: false, reason: null }),
        ),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByText('Hello!')).toBeInTheDocument()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('sends a typed question with the CSRF token', async () => {
    stubApi({ ...signedIn, [SEND]: () => answered('Within 30 days [1].') })
    renderApp('/app/chat')
    await screen.findByRole('button', { name: STARTERS[0] })

    fireEvent.change(input(), { target: { value: 'Can I return shoes?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    await screen.findByRole('button', { name: /Returns and refunds/ })
    const send = vi.mocked(fetch).mock.calls.find(([url]) => url === '/chat/conv-1/messages')
    expect(new Headers(send?.[1]?.headers).get('X-CSRF-Token')).toBe('token')
    expect(sentBodies()).toEqual([{ content: 'Can I return shoes?' }])
  })

  it('shows the wait from Retry-After when the visitor is over the message limit', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        Response.json(
          { detail: 'Too many messages' },
          { status: 429, headers: { 'Retry-After': '1800' } },
        ),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "You've sent a lot of messages. Try again in 30 minutes.",
    )
  })

  it('says when the demo budget is used up', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        Response.json(
          { detail: 'budget_exhausted' },
          { status: 429, headers: { 'Retry-After': '3600' } },
        ),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "The demo's daily AI budget is used up; try again tomorrow.",
    )
  })

  it('shows a generic error with a retry for an error event', async () => {
    let sends = 0
    stubApi({
      ...signedIn,
      [SEND]: () =>
        ++sends === 1
          ? streamOf(
              event('token', { text: 'Returns ' }),
              event('error', { code: 'provider_error', message: 'unavailable' }),
            )
          : answered('Within 30 days [1].'),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])
    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByText('Within 30 days [1].')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(sentBodies()).toEqual([{ content: STARTERS[0] }, { content: STARTERS[0] }])
  })

  it('says when the budget ran out during the turn', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        streamOf(event('error', { code: 'budget_exhausted', message: 'budget text' })),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByRole('alert')).toHaveTextContent(
      "The demo's daily AI budget is used up; try again tomorrow.",
    )
  })

  it('shows a generic error when the stream ends without done', async () => {
    stubApi({ ...signedIn, [SEND]: () => streamOf(event('token', { text: 'Returns ' })) })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')
  })

  it('shows answer text as text, never as HTML', async () => {
    stubApi({ ...signedIn, [SEND]: () => answered('<b>bold</b> [1]') })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByText('<b>bold</b> [1]')).toBeInTheDocument()
    expect(document.querySelector('b')).toBeNull()
  })

  it('replaces the streamed text on a replace event', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        streamOf(
          event('token', { text: 'Returns take 30 days [7].' }),
          event('replace', { text: ABSTAIN, reason: 'citation_check' }),
          event('suggestions', {
            items: STARTERS,
            human_offer: { label: 'Talk to a person', contact: 'help@veloura.example' },
          }),
          event('done', { message_id: 'msg-1', abstained: true, reason: 'citation_check' }),
        ),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByText(ABSTAIN)).toBeInTheDocument()
    expect(screen.queryByText('Returns take 30 days [7].')).not.toBeInTheDocument()
  })

  it('offers a person on an abstained answer and shows the contact without a request', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        streamOf(
          event('token', { text: ABSTAIN }),
          event('suggestions', {
            items: STARTERS,
            human_offer: { label: 'Talk to a person', contact: 'help@veloura.example' },
          }),
          event('done', { message_id: 'msg-1', abstained: true, reason: 'low_score' }),
        ),
    })
    renderApp('/app/chat')
    await ask(STARTERS[0])
    const offer = await screen.findByRole('button', { name: 'Talk to a person' })
    const requests = vi.mocked(fetch).mock.calls.length

    fireEvent.click(offer)

    expect(await screen.findByText(/help@veloura\.example/)).toBeInTheDocument()
    await waitFor(() => expect(vi.mocked(fetch).mock.calls).toHaveLength(requests))
  })
})

const summary = (id: string, status: string) => ({
  id,
  status,
  created_at: '2026-03-01T10:00:00Z',
  updated_at: '2026-03-01T10:00:00Z',
})

const saved = (
  id: string,
  role: string,
  content: string,
  steps: { name: string; status: string }[] = [],
) => ({
  id,
  role,
  content,
  citations: [],
  created_at: '2026-03-01T10:00:00Z',
  steps,
})

const detail = (id: string, status: string, ...messages: ReturnType<typeof saved>[]) => ({
  id,
  status,
  starter_questions: STARTERS,
  messages,
})

const REFUND_ASK = 'Refund VO-10023, wrong size'
const AWAITING_TEXT = 'Your refund request is waiting for review.'
const awaitingMessages = [
  saved('m1', 'user', REFUND_ASK),
  saved('m2', 'assistant', AWAITING_TEXT),
]

describe('ChatPage reload, reopen and review', () => {
  it('opens the awaiting conversation, not the newer closed one, and creates none (AC32)', async () => {
    const calls = stubApi({
      'GET /auth/me': () => Response.json(CUSTOMER),
      'GET /conversations': () =>
        Response.json([summary('conv-new', 'closed'), summary('conv-old', 'awaiting_approval')]),
      'GET /conversations/conv-old': () =>
        Response.json(detail('conv-old', 'awaiting_approval', ...awaitingMessages)),
    })
    renderApp('/app/chat')

    expect(await screen.findByText(AWAITING_TEXT)).toBeInTheDocument()
    expect(calls).not.toContain('POST /conversations')
  })

  it('creates a conversation when none is open', async () => {
    const calls = stubApi({
      ...signedIn,
      'GET /conversations': () => Response.json([summary('conv-x', 'closed')]),
    })
    renderApp('/app/chat')

    await screen.findByRole('button', { name: STARTERS[0] })
    expect(calls).toContain('POST /conversations')
  })

  it('shows the saved messages after a remount (AC24)', async () => {
    stubApi({
      'GET /auth/me': () => Response.json(CUSTOMER),
      'GET /conversations': () => Response.json([summary('conv-1', 'active')]),
      'GET /conversations/conv-1': () =>
        Response.json(
          detail('conv-1', 'active', saved('m1', 'user', 'Hi there'), saved('m2', 'assistant', 'Hello!')),
        ),
    })
    renderApp('/app/chat')

    expect(await screen.findByText('Hello!')).toBeInTheDocument()
    expect(screen.getByText('Hi there')).toBeInTheDocument()
    expect(input()).toBeEnabled()
  })

  it('shows the saved steps after a reload, and the approval row while waiting', async () => {
    stubApi({
      'GET /auth/me': () => Response.json(CUSTOMER),
      'GET /conversations': () => Response.json([summary('conv-1', 'awaiting_approval')]),
      'GET /conversations/conv-1': () =>
        Response.json(
          detail(
            'conv-1',
            'awaiting_approval',
            saved('m1', 'user', REFUND_ASK),
            saved('m2', 'assistant', AWAITING_TEXT, [{ name: 'request_refund', status: 'ok' }]),
          ),
        ),
    })
    renderApp('/app/chat')

    expect(await screen.findByText(AWAITING_TEXT)).toBeInTheDocument()
    expect(screen.getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Checked the refund request',
      "Waiting for our team's approval",
    ])
  })

  it('shows the completed refund step, and no approval row, once the admin has decided', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let polls = 0
      stubApi({
        ...signedIn,
        'GET /conversations': () => Response.json([summary('conv-1', 'awaiting_approval')]),
        'GET /conversations/conv-1': () =>
          Response.json(
            ++polls < 2
              ? detail(
                  'conv-1',
                  'awaiting_approval',
                  saved('m1', 'user', REFUND_ASK),
                  saved('m2', 'assistant', AWAITING_TEXT, [{ name: 'request_refund', status: 'ok' }]),
                )
              : detail(
                  'conv-1',
                  'active',
                  saved('m1', 'user', REFUND_ASK),
                  saved('m2', 'assistant', AWAITING_TEXT, [{ name: 'request_refund', status: 'ok' }]),
                  saved('m3', 'assistant', 'Your refund was approved.', [
                    { name: 'execute_mock_refund', status: 'ok' },
                  ]),
                ),
          ),
      })
      renderApp('/app/chat')
      expect(await screen.findByText("Waiting for our team's approval")).toBeInTheDocument()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(8000)
      })

      expect(await screen.findByText('Refund completed (demo)')).toBeInTheDocument()
      expect(screen.queryByText("Waiting for our team's approval")).not.toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows a saved message that has no steps field', async () => {
    const legacy: Record<string, unknown> = { ...saved('m2', 'assistant', 'Hello!') }
    delete legacy.steps // saved before steps existed
    stubApi({
      'GET /auth/me': () => Response.json(CUSTOMER),
      'GET /conversations': () => Response.json([summary('conv-1', 'active')]),
      'GET /conversations/conv-1': () =>
        Response.json({
          id: 'conv-1',
          status: 'active',
          starter_questions: STARTERS,
          messages: [saved('m1', 'user', 'Hi there'), legacy],
        }),
    })
    renderApp('/app/chat')

    expect(await screen.findByText('Hello!')).toBeInTheDocument()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('shows "awaiting review" with the input disabled for an awaiting status', async () => {
    stubApi({
      'GET /auth/me': () => Response.json(CUSTOMER),
      'GET /conversations': () => Response.json([summary('conv-1', 'awaiting_approval')]),
      'GET /conversations/conv-1': () =>
        Response.json(detail('conv-1', 'awaiting_approval', ...awaitingMessages)),
    })
    renderApp('/app/chat')

    expect(await screen.findByText('Awaiting review')).toBeInTheDocument()
    expect(input()).toBeDisabled()
  })

  it('shows "awaiting review" after an awaiting_approval event, then the outcome by polling', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let polls = 0
      stubApi({
        ...signedIn,
        [SEND]: () =>
          streamOf(
            event('token', { text: AWAITING_TEXT }),
            event('awaiting_approval', {}),
          ),
        'GET /conversations/conv-1': () =>
          Response.json(
            ++polls < 2
              ? detail('conv-1', 'awaiting_approval', ...awaitingMessages)
              : detail(
                  'conv-1',
                  'active',
                  ...awaitingMessages,
                  saved('m3', 'assistant', 'Your refund was approved <script>x</script>'),
                ),
          ),
      })
      renderApp('/app/chat')
      fireEvent.change(await screen.findByRole('textbox', { name: 'Your question' }), {
        target: { value: REFUND_ASK },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))

      expect(await screen.findByText('Awaiting review')).toBeInTheDocument()
      expect(input()).toBeDisabled()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000)
      })
      expect(screen.getByText('Awaiting review')).toBeInTheDocument()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(4000)
      })

      // The outcome is text: the <script> is shown, not run or parsed (AC37).
      expect(
        await screen.findByText('Your refund was approved <script>x</script>'),
      ).toBeInTheDocument()
      expect(document.querySelector('script')).toBeNull()
      expect(screen.queryByText('Awaiting review')).not.toBeInTheDocument()
      expect(input()).toBeEnabled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('says the assistant is still answering on a 409 busy', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () => Response.json({ detail: 'conversation_busy' }, { status: 409 }),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByRole('alert')).toHaveTextContent('still answering, try again')
  })

  it('switches to awaiting review on a 409 awaiting_approval', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () => Response.json({ detail: 'awaiting_approval' }, { status: 409 }),
      'GET /conversations/conv-1': () =>
        Response.json(detail('conv-1', 'awaiting_approval', ...awaitingMessages)),
    })
    renderApp('/app/chat')

    await ask(STARTERS[0])

    expect(await screen.findByText('Awaiting review')).toBeInTheDocument()
    expect(input()).toBeDisabled()
  })

  it('"Review as admin" switches to the admin page', async () => {
    const admin = { ...CUSTOMER, role: 'admin', can_return_to_customer: true }
    let session: UserInfo = CUSTOMER
    stubApi({
      ...signedIn,
      'GET /auth/me': () => Response.json(session),
      'POST /demo/admin': () => {
        session = admin as UserInfo
        return Response.json(admin)
      },
      'GET /documents': () => Response.json([]),
      'GET /admin/approvals': () => Response.json([]),
    })
    renderApp('/app/chat')

    fireEvent.click(await screen.findByRole('button', { name: 'Review as admin' }))

    expect(await screen.findByRole('heading', { name: 'Refund approvals' })).toBeInTheDocument()
  })
})
