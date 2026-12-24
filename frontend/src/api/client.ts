/**
 * The one place that calls the API. URLs are relative: the SPA and the API share an origin
 * (the Vite proxy in development), so the browser sends the session cookie by itself.
 */

/** Any answer that isn't 2xx. */
export class ApiError extends Error {
  readonly status: number

  constructor(status: number) {
    super(`API returned ${status}`)
    this.status = status
  }
}

/** No session, or it has expired: the user has to sign in again. */
export class UnauthorizedError extends ApiError {
  constructor() {
    super(401)
  }
}

/** Too many requests; the API says how long to wait. */
export class RateLimitError extends ApiError {
  readonly retryAfterSeconds: number

  constructor(retryAfterSeconds: number) {
    super(429)
    this.retryAfterSeconds = retryAfterSeconds
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init)
  if (response.status === 401) throw new UnauthorizedError()
  if (response.status === 429) {
    throw new RateLimitError(Number(response.headers.get('Retry-After')) || 60)
  }
  if (!response.ok) throw new ApiError(response.status)
  // 204 has no body to parse; callers of such routes use T = void.
  return (response.status === 204 ? undefined : await response.json()) as T
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

/**
 * A fresh CSRF token for the current session. Not cached, because it only works for the session
 * it was issued in, and that changes on login, logout and expiry. The chat's streamed POST uses
 * it directly, since it can't go through apiPost.
 */
export async function csrfToken(): Promise<string> {
  const { csrf_token } = await apiGet<{ csrf_token: string }>('/auth/csrf')
  return csrf_token
}

/** A POST body: JSON, or a form with files. */
export interface PostBody {
  json?: unknown
  form?: FormData
}

/**
 * POST with a CSRF token, fetched each time (see csrfToken).
 *
 * A FormData body gets no Content-Type from us: the browser must set it, because only the
 * browser knows the multipart boundary it writes into the body.
 */
export async function apiPost<T>(path: string, body?: PostBody): Promise<T> {
  const headers: Record<string, string> = { 'X-CSRF-Token': await csrfToken() }
  let payload: BodyInit | undefined
  if (body?.form) {
    payload = body.form
  } else if (body?.json !== undefined) {
    headers['Content-Type'] = 'application/json'
    payload = JSON.stringify(body.json)
  }
  return request<T>(path, { method: 'POST', headers, body: payload })
}
