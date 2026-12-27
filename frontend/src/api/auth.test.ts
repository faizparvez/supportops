import { afterEach, describe, expect, it, vi } from 'vitest'

import { stubApi } from '@/test/api'

import { backToCustomer } from './auth'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('backToCustomer', () => {
  it('posts to /demo/back-to-customer and returns the customer session', async () => {
    const info = { role: 'customer', can_return_to_customer: false }
    const calls = stubApi({ 'POST /demo/back-to-customer': () => Response.json(info) })

    expect(await backToCustomer()).toEqual(info)
    expect(calls).toContain('POST /demo/back-to-customer')
  })
})
