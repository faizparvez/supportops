import { afterEach, describe, expect, it, vi } from 'vitest'

import { stubApi } from '@/test/api'

import { fetchActivity } from './activity'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('fetchActivity', () => {
  it('returns the rows from /admin/activity', async () => {
    stubApi({ 'GET /admin/activity': () => Response.json([]) })

    expect(await fetchActivity()).toEqual([])
  })
})
