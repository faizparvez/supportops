import { RateLimitError } from '@/api/client'

/** The text a visitor sees for a failed request: what to do, not what broke. */
export function errorMessage(error: unknown): string {
  if (error instanceof RateLimitError) {
    const minutes = Math.ceil(error.retryAfterSeconds / 60)
    const wait = minutes === 1 ? '1 minute' : `${minutes} minutes`
    return `Too many demo sessions from your network. Try again in ${wait}.`
  }
  return 'Something went wrong. Please try again.'
}
