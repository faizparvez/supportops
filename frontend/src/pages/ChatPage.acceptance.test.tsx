// Acceptance tests for spec 04 (M3), the SPA chat page, written from the spec as a contract.
// They cover the parts of AC37 / R45-R48 the build-time ChatPage tests leave open.
//
// R48 (AC37): 'shows a generic error with a retry when the conversation is not found'
// R45, R47 (AC37): 'shows suggestions as buttons after done, and a click sends that question'
// R47 (AC37): 'shows each citation chip with its label and title under the answer'

import { fireEvent, screen, waitFor } from '@testing-library/react'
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

const STARTERS = ['How long do I have to return an item?', 'How long does delivery take?']
const SUGGESTIONS = ['Do gift cards expire?', 'Does the Courtside sneaker run small?']
const SEND = 'POST /chat/conv-1/messages'

const signedIn = {
  'GET /auth/me': () => Response.json(CUSTOMER),
  'GET /conversations': () => Response.json([]),
  'POST /conversations': () =>
    Response.json({ id: 'conv-1', starter_questions: STARTERS }, { status: 201 }),
}

/** One SSE event as the server writes it. */
const event = (name: string, data: object) => `event: ${name}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`

/** A complete answer: tokens, citations, suggestions, done. */
function answer(text: string, citations: { label: number; title: string }[] = []) {
  const body = [
    event('token', { text }),
    ...citations.map(({ label, title }) =>
      event('citation', {
        label,
        chunk_id: `chunk-${label}`,
        document_id: `doc-${label}`,
        title,
        excerpt: `Excerpt of ${title}.`,
      }),
    ),
    event('suggestions', { items: SUGGESTIONS, human_offer: null }),
    event('done', { message_id: 'msg-1', abstained: false, reason: null }),
  ].join('')
  return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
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

describe('ChatPage (spec 04 acceptance)', () => {
  // R48: a 404 shows a generic "Something went wrong" with a retry button
  it('shows a generic error with a retry when the conversation is not found', async () => {
    let sends = 0
    stubApi({
      ...signedIn,
      [SEND]: () =>
        ++sends === 1
          ? Response.json({ detail: 'Not found' }, { status: 404 })
          : answer('Within 30 days [1].', [{ label: 1, title: 'Returns and refunds' }]),
    })
    renderApp('/app/chat')

    fireEvent.click(await screen.findByRole('button', { name: STARTERS[0] }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))

    expect(await screen.findByText('Within 30 days [1].')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(sentBodies()).toEqual([{ content: STARTERS[0] }, { content: STARTERS[0] }])
  })

  // R45, R47: suggestions show as buttons, and a button sends its question as a message
  it('shows suggestions as buttons after done, and a click sends that question', async () => {
    stubApi({ ...signedIn, [SEND]: () => answer('Within 30 days [1].') })
    renderApp('/app/chat')

    fireEvent.click(await screen.findByRole('button', { name: STARTERS[0] }))

    for (const question of SUGGESTIONS) {
      expect(await screen.findByRole('button', { name: question })).toBeInTheDocument()
    }
    fireEvent.click(screen.getByRole('button', { name: SUGGESTIONS[1] }))

    await waitFor(() =>
      expect(sentBodies()).toEqual([{ content: STARTERS[0] }, { content: SUGGESTIONS[1] }]),
    )
  })

  // R47: citation chips show the label and the document title, one per citation
  it('shows each citation chip with its label and title under the answer', async () => {
    stubApi({
      ...signedIn,
      [SEND]: () =>
        answer('Returns take 30 days [1] and refunds a week [2].', [
          { label: 1, title: 'Returns and refunds' },
          { label: 2, title: 'Shipping and delivery' },
        ]),
    })
    renderApp('/app/chat')

    fireEvent.click(await screen.findByRole('button', { name: STARTERS[0] }))

    const first = await screen.findByRole('button', { name: /Returns and refunds/ })
    const second = await screen.findByRole('button', { name: /Shipping and delivery/ })
    expect(first).toHaveTextContent('1')
    expect(second).toHaveTextContent('2')
    expect(first).toHaveAccessibleDescription('Excerpt of Returns and refunds.')
  })
})
