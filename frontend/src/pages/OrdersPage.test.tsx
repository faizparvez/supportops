import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { UserInfo } from '@/api/auth'
import type { Order } from '@/api/orders'
import { apiError, stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const CUSTOMER: UserInfo = {
  role: 'customer',
  tenant_name: 'Veloura Outfitters',
  is_demo: true,
  expires_at: '2026-03-02T12:00:00Z',
  can_upload: false,
  can_return_to_customer: false,
}

const ORDERS: Order[] = [
  {
    id: 'order-2',
    order_number: 'VO-10026',
    status: 'shipped',
    placed_at: '2026-02-24T12:00:00Z',
    delivered_at: null,
    total_cents: 14500,
    currency: 'USD',
    items: [item({ name: 'Packable Rain Jacket', size: 'M' })],
  },
  {
    id: 'order-1',
    order_number: 'VO-10024',
    status: 'delivered',
    placed_at: '2026-02-22T12:00:00Z',
    delivered_at: '2026-02-26T12:00:00Z',
    total_cents: 8650,
    currency: 'USD',
    items: [
      item({ name: 'Fleece Pullover Hoodie', size: null }),
      item({ name: 'Last Season Graphic Tee', size: 'M', qty: 2, final_sale: true }),
    ],
  },
]

function item(changes: Partial<Order['items'][number]>) {
  return { sku: 'SKU', name: '', size: null, qty: 1, price_cents: 100, final_sale: false, ...changes }
}

const signedIn = {
  'GET /auth/me': () => Response.json(CUSTOMER),
  'GET /orders': () => Response.json(ORDERS),
}

const loginPage = () => screen.findByRole('button', { name: 'Try as customer' })

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('OrdersPage', () => {
  it('opens after "Try as customer"', async () => {
    stubApi({ ...signedIn, 'POST /demo/customer': () => Response.json(CUSTOMER, { status: 201 }) })
    const cache = renderApp('/app/login')
    cache.setQueryData(['previous visitor'], 'private')

    fireEvent.click(await loginPage())

    expect(await screen.findByRole('heading', { name: 'My orders' })).toBeInTheDocument()
    expect(cache.getQueryData(['previous visitor'])).toBeUndefined()
  })

  it('shows number, status, dates, items and total of each order', async () => {
    stubApi(signedIn)
    renderApp('/app/orders')

    const shipped = within(await screen.findByRole('article', { name: 'Order VO-10026' }))
    expect(shipped.getByText('Shipped')).toBeInTheDocument()
    expect(shipped.getByText('Placed Feb 24, 2026')).toBeInTheDocument()
    expect(shipped.queryByText(/^Delivered/)).not.toBeInTheDocument()
    expect(shipped.getByText('1 × Packable Rain Jacket, size M')).toBeInTheDocument()
    expect(shipped.getByText('$145.00')).toBeInTheDocument()

    const delivered = within(screen.getByRole('article', { name: 'Order VO-10024' }))
    expect(delivered.getByText('Delivered Feb 26, 2026')).toBeInTheDocument()
    expect(delivered.getByText('1 × Fleece Pullover Hoodie')).toBeInTheDocument()
    expect(delivered.getByText('2 × Last Season Graphic Tee, size M')).toBeInTheDocument()
    expect(delivered.getByText('Final sale')).toBeInTheDocument()
    expect(delivered.getByText('$86.50')).toBeInTheDocument()
  })

  it('links to the chat', async () => {
    stubApi(signedIn)
    renderApp('/app/orders')

    const link = await screen.findByRole('link', { name: /Ask a question/ })
    expect(link).toHaveAttribute('href', '/app/chat')
  })

  it('says so when there are no orders', async () => {
    stubApi({ ...signedIn, 'GET /orders': () => Response.json([]) })
    renderApp('/app/orders')

    expect(await screen.findByText('You have no orders yet.')).toBeInTheDocument()
  })

  it('shows a readable message when the orders fail to load', async () => {
    stubApi({ ...signedIn, 'GET /orders': () => apiError(500) })
    renderApp('/app/orders')

    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')
  })

  it.each(['GET /auth/me', 'GET /orders'])(
    'returns to login and forgets everything when %s gives 401',
    async (call) => {
      stubApi({ ...signedIn, [call]: () => apiError(401) })
      const cache = renderApp('/app/orders')
      cache.setQueryData(['leftover'], 'private')

      await loginPage()

      expect(screen.getByRole('status')).toHaveTextContent('Your session has expired')
      await waitFor(() => expect(cache.getQueryCache().getAll()).toEqual([]))
    },
  )

  it('signs out, and forgets everything', async () => {
    const calls = stubApi({
      ...signedIn,
      'POST /auth/logout': () => new Response(null, { status: 204 }),
    })
    const cache = renderApp('/app/orders')
    await screen.findByRole('article', { name: 'Order VO-10026' })

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await loginPage()

    expect(calls).toContain('POST /auth/logout')
    await waitFor(() => expect(cache.getQueryCache().getAll()).toEqual([]))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('stays signed in, and says so, when signing out fails', async () => {
    stubApi({ ...signedIn, 'POST /auth/logout': () => apiError(500) })
    renderApp('/app/orders')

    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Something went wrong')
  })
})
