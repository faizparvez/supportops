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
 * POST with a CSRF token. The token is fetched each time, not cached, because it only works for
 * the session it was issued in, and that changes on login, logout and expiry.
 */
export async function apiPost<T>(path: string): Promise<T> {
  const { csrf_token } = await apiGet<{ csrf_token: string }>('/auth/csrf')
  return request<T>(path, { method: 'POST', headers: { 'X-CSRF-Token': csrf_token } })
}
