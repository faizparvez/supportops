import { ApiError, RateLimitError } from '@/api/client'

const GENERIC = 'Something went wrong. Please try again.'

/** The text a visitor sees for a failed request: what to do, not what broke. */
export function errorMessage(error: unknown): string {
  if (error instanceof RateLimitError) {
    const minutes = Math.ceil(error.retryAfterSeconds / 60)
    const wait = minutes === 1 ? '1 minute' : `${minutes} minutes`
    return `Too many demo sessions from your network. Try again in ${wait}.`
  }
  return GENERIC
}

const UPLOAD_MESSAGES: Record<number, string> = {
  403: "You don't have permission to upload documents.",
  413: 'This file is too large.',
  415: 'Only Markdown (.md, .markdown) and PDF files are supported.',
  422: 'This file is empty.',
}

/** Why an upload was refused, in words an admin can act on. */
export function uploadErrorMessage(error: unknown): string {
  return (error instanceof ApiError && UPLOAD_MESSAGES[error.status]) || GENERIC
}

/** One message for every wrong tenant, email or password, so it never says which was wrong. */
export function adminLoginErrorMessage(error: unknown): string {
  return error instanceof ApiError && error.status === 401
    ? 'Sign-in failed. Check your details and try again.'
    : GENERIC
}
