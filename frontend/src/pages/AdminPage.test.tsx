import { fireEvent, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { UserInfo } from '@/api/auth'
import { stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

const ADMIN: UserInfo = {
  role: 'admin',
  tenant_name: 'Veloura Outfitters',
  is_demo: true,
  expires_at: null,
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('AdminPage', () => {
  it('opens after "Try as admin" and shows role and tenant, without asking for orders', async () => {
    const calls = stubApi({
      'POST /demo/admin': () => Response.json(ADMIN),
      'GET /auth/me': () => Response.json(ADMIN),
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
    const calls = stubApi({ 'GET /auth/me': () => Response.json(ADMIN) })
    renderApp('/app/orders')

    expect(await screen.findByRole('heading', { name: 'Admin' })).toBeInTheDocument()
    expect(calls).not.toContain('GET /orders')
  })

  it('sends a customer who opens this page to their orders', async () => {
    stubApi({
      'GET /auth/me': () => Response.json({ ...ADMIN, role: 'customer' }),
      'GET /orders': () => Response.json([]),
    })
    renderApp('/app/admin')

    expect(await screen.findByRole('heading', { name: 'My orders' })).toBeInTheDocument()
  })
})
