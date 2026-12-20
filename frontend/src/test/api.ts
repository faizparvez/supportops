import { vi } from 'vitest'

type Handler = () => Response | Promise<Response>

/**
 * Replace fetch with canned answers, keyed like 'GET /orders'. Returns the calls made, in order.
 * A call to anything not listed is an error. GET /auth/csrf is always answered.
 */
export function stubApi(handlers: Record<string, Handler>): string[] {
  const calls: string[] = []
  const all: Record<string, Handler> = {
    'GET /auth/csrf': () => Response.json({ csrf_token: 'token' }),
    ...handlers,
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const call = `${init?.method ?? 'GET'} ${url}`
      calls.push(call)
      const handler = all[call]
      if (!handler) throw new Error(`unexpected API call: ${call}`)
      return handler()
    }),
  )
  return calls
}

/** An error answer in FastAPI's format. */
export function apiError(status: number, headers?: HeadersInit): Response {
  return Response.json({ detail: 'error' }, { status, headers })
}
