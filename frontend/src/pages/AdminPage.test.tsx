import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { UserInfo } from '@/api/auth'
import type { DocumentStatus, DocumentSummary } from '@/api/documents'
import { apiError, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const ADMIN: UserInfo = {
  role: 'admin',
  tenant_name: 'Veloura Outfitters',
  is_demo: true,
  expires_at: null,
  can_upload: false,
  can_return_to_customer: false,
}

const UPLOAD_ADMIN: UserInfo = { ...ADMIN, is_demo: false, can_upload: true }

function doc(title: string, status: DocumentStatus, error: string | null = null): DocumentSummary {
  return {
    id: title,
    title,
    source_type: title.endsWith('.pdf') ? 'pdf' : 'md',
    size_bytes: 1024,
    status,
    error,
    chunk_count: status === 'indexed' ? 4 : 0,
    created_at: '2026-12-21T10:00:00Z',
    updated_at: '2026-12-21T10:05:00Z',
  }
}

/** Answers the list from a queue: each GET takes the next answer, the last one repeats. */
function listAnswers(...answers: DocumentSummary[][]) {
  let call = 0
  return () => Response.json(answers[Math.min(call++, answers.length - 1)])
}

function chooseFile(name: string) {
  const input = screen.getByLabelText('Document file')
  fireEvent.change(input, { target: { files: [new File(['# hi'], name)] } })
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('AdminPage', () => {
  it('opens after "Try as admin" and shows role and tenant, without asking for orders', async () => {
    const calls = stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'POST /demo/admin': () => Response.json(ADMIN),
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () => Response.json([]),
    })
    renderApp('/app/login')

    fireEvent.click(await screen.findByRole('button', { name: 'Try as admin' }))

    expect(await screen.findByRole('heading', { name: 'Admin' })).toBeInTheDocument()
    expect((await screen.findByText('Role')).nextSibling).toHaveTextContent('admin')
    expect(screen.getByText('Company').nextSibling).toHaveTextContent('Veloura Outfitters')
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    expect(calls).not.toContain('GET /orders')
  })

  it('sends an admin who opens the orders page here', async () => {
    const calls = stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () => Response.json([]),
    })
    renderApp('/app/orders')

    expect(await screen.findByRole('heading', { name: 'Admin' })).toBeInTheDocument()
    expect(calls).not.toContain('GET /orders')
  })

  it('sends a customer who opens this page to their orders', async () => {
    stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json({ ...ADMIN, role: 'customer' }),
      'GET /orders': () => Response.json([]),
    })
    renderApp('/app/admin')

    expect(await screen.findByRole('heading', { name: 'My orders' })).toBeInTheDocument()
  })
})

describe('AdminPage activity', () => {
  it('shows the agent activity between the approvals and the documents', async () => {
    stubApi({
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () => Response.json([]),
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
    })
    renderApp('/app/admin')

    const headings = (await screen.findAllByRole('heading', { level: 2 })).map((h) => h.textContent)
    expect(headings).toEqual(['Refund approvals', 'Agent activity', 'Documents'])
    expect(
      await screen.findByText('No agent activity yet. Ask something in the chat.'),
    ).toBeInTheDocument()
  })
})

describe('AdminPage approvals', () => {
  it('shows the approvals queue', async () => {
    stubApi({
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () => Response.json([]),
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
    })
    renderApp('/app/admin')

    expect(await screen.findByRole('heading', { name: 'Refund approvals' })).toBeInTheDocument()
    expect(await screen.findByText('No refunds are waiting for review.')).toBeInTheDocument()
  })

  it('offers "Back to my chat" only with can_return_to_customer', async () => {
    stubApi({
      'GET /auth/me': () => Response.json({ ...ADMIN, can_return_to_customer: true }),
      'GET /documents': () => Response.json([]),
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'POST /demo/back-to-customer': () => Response.json({ ...ADMIN, role: 'customer' }),
      'GET /conversations': () => Response.json([]),
    })
    renderApp('/app/admin')

    expect(await screen.findByRole('button', { name: 'Back to my chat' })).toBeInTheDocument()
  })

  it('hides "Back to my chat" for an admin who did not come from a chat', async () => {
    stubApi({
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () => Response.json([]),
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
    })
    renderApp('/app/admin')

    await screen.findByRole('heading', { name: 'Refund approvals' })
    expect(screen.queryByRole('button', { name: 'Back to my chat' })).not.toBeInTheDocument()
  })
})

describe('AdminPage documents', () => {
  it('shows each status and the error text', async () => {
    stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () =>
        Response.json([
          doc('a.md', 'queued'),
          doc('b.md', 'processing'),
          doc('c.md', 'indexed'),
          doc('d.pdf', 'failed', 'Could not read this PDF'),
        ]),
    })
    renderApp('/app/admin')

    const failed = await screen.findByRole('article', { name: 'Document d.pdf' })
    expect(within(failed).getByText('Failed')).toBeInTheDocument()
    expect(within(failed).getByText('Could not read this PDF')).toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Document a.md' })).getByText('Queued'))
      .toBeInTheDocument()
    expect(
      within(screen.getByRole('article', { name: 'Document b.md' })).getByText('Processing'),
    ).toBeInTheDocument()
    expect(within(screen.getByRole('article', { name: 'Document c.md' })).getByText('Indexed'))
      .toBeInTheDocument()
  })

  it('polls every 3 seconds and stops once every document is indexed or failed', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const calls = stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': listAnswers(
        [doc('a.md', 'processing')],
        [doc('a.md', 'indexed'), doc('b.pdf', 'failed', 'Document too large')],
      ),
    })
    const lists = () => calls.filter((c) => c === 'GET /documents').length
    renderApp('/app/admin')
    await screen.findByText('Processing')

    await vi.advanceTimersByTimeAsync(3000)
    await screen.findByText('Indexed')
    expect(lists()).toBe(2)

    await vi.advanceTimersByTimeAsync(9000)
    expect(lists()).toBe(2)
  })

  it('hides the form and says why when the admin may not upload', async () => {
    stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json(ADMIN),
      'GET /documents': () => Response.json([]),
    })
    renderApp('/app/admin')

    expect(await screen.findByText('Uploads are disabled in the demo.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Document file')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument()
  })

  it('uploads with the CSRF token and a form body, then refreshes the list', async () => {
    const calls = stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json(UPLOAD_ADMIN),
      'GET /documents': listAnswers([], [doc('faq.md', 'queued')]),
      'POST /documents': () =>
        Response.json({ id: 'faq.md', title: 'faq.md', status: 'queued' }, { status: 202 }),
    })
    renderApp('/app/admin')
    expect(await screen.findByLabelText('Document file')).toHaveAttribute(
      'accept',
      '.md,.markdown,.pdf',
    )

    chooseFile('faq.md')
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }))

    expect(await screen.findByRole('article', { name: 'Document faq.md' })).toBeInTheDocument()
    const post = vi.mocked(fetch).mock.calls.find(([, init]) => init?.method === 'POST')?.[1]
    expect(new Headers(post?.headers).get('X-CSRF-Token')).toBe('token')
    expect(post?.body).toBeInstanceOf(FormData)
    expect(calls.filter((c) => c === 'GET /documents')).toHaveLength(2)
  })

  it.each([
    [403, "You don't have permission to upload documents."],
    [413, 'This file is too large.'],
    [415, 'Only Markdown (.md, .markdown) and PDF files are supported.'],
  ])('shows a readable message for %i', async (status, message) => {
    stubApi({
      'GET /admin/approvals': () => Response.json([]),
      'GET /admin/activity': () => Response.json([]),
      'GET /auth/me': () => Response.json(UPLOAD_ADMIN),
      'GET /documents': () => Response.json([]),
      'POST /documents': () => apiError(status),
    })
    renderApp('/app/admin')
    await screen.findByLabelText('Document file')

    chooseFile('notes.md')
    fireEvent.click(screen.getByRole('button', { name: 'Upload' }))

    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent(message))
  })
})
