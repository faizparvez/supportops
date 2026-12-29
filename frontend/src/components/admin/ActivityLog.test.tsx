import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ActivityRow } from '@/api/activity'
import { apiError, stubApi } from '@/test/api'

import { ActivityLog } from './ActivityLog'

function row(overrides: Partial<ActivityRow> = {}): ActivityRow {
  return {
    id: 'c1',
    created_at: '2026-12-20T10:00:00Z',
    tool_name: 'lookup_order',
    status: 'ok',
    result_summary: 'found VO-10023',
    latency_ms: 42,
    order_number: 'VO-10023',
    ...overrides,
  }
}

function renderLog() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <ActivityLog />
    </QueryClientProvider>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('ActivityLog', () => {
  it('says so when there is no activity', async () => {
    stubApi({ 'GET /admin/activity': () => Response.json([]) })
    renderLog()

    expect(
      await screen.findByText('No agent activity yet. Ask something in the chat.'),
    ).toBeInTheDocument()
  })

  it('shows a plain label, the order, the summary, the latency and the status', async () => {
    stubApi({ 'GET /admin/activity': () => Response.json([row()]) })
    renderLog()

    const item = (await screen.findByText('Looked up the order')).closest('li') as HTMLElement
    expect(within(item).getByText(/VO-10023/, { selector: 'span' })).toBeInTheDocument()
    expect(within(item).getByText('found VO-10023')).toBeInTheDocument()
    expect(within(item).getByText(/42 ms/)).toBeInTheDocument()
    expect(within(item).getByText('ok')).toBeInTheDocument()
  })

  it('labels the refund steps the way the chat does', async () => {
    stubApi({
      'GET /admin/activity': () =>
        Response.json([
          row({ id: 'a', tool_name: 'execute_mock_refund' }),
          row({ id: 'b', tool_name: 'request_refund' }),
          row({ id: 'c', tool_name: 'request_refund', status: 'refused' }),
        ]),
    })
    renderLog()

    expect(await screen.findByText('Refund completed (demo)')).toBeInTheDocument()
    expect(screen.getByText('Checked the refund request')).toBeInTheDocument()
    expect(screen.getByText('Refund rules not met')).toBeInTheDocument()
    expect(screen.getByText('refused')).toBeInTheDocument()
  })

  it('shows an error call as an error and omits a missing order number', async () => {
    stubApi({
      'GET /admin/activity': () =>
        Response.json([row({ status: 'error', order_number: null, result_summary: 'TimeoutError' })]),
    })
    renderLog()

    const item = (await screen.findByText("Couldn't complete this step")).closest('li') as HTMLElement
    expect(within(item).getByText('error')).toBeInTheDocument()
    expect(item.textContent).not.toContain('·  ')
    expect(item.textContent).not.toContain('null')
  })

  it('renders a summary as text, never as HTML', async () => {
    stubApi({
      'GET /admin/activity': () =>
        Response.json([row({ result_summary: '<img src=x onerror=alert(1)>' })]),
    })
    renderLog()

    expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeInTheDocument()
    expect(document.querySelector('img')).toBeNull()
  })

  it('shows an error notice when the request fails', async () => {
    stubApi({ 'GET /admin/activity': () => apiError(500) })
    renderLog()

    expect(await screen.findByRole('alert')).toBeInTheDocument()
  })
})
