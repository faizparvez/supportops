import { ChatLimitError, ConversationStateError } from '@/api/chat'
import { ApiError, RateLimitError } from '@/api/client'

const GENERIC = 'Something went wrong. Please try again.'

/** "1 minute" or "N minutes", rounded up, for a Retry-After wait. */
function waitText(seconds: number): string {
  const minutes = Math.ceil(seconds / 60)
  return minutes === 1 ? '1 minute' : `${minutes} minutes`
}

/** The words for the ADR-0018 budget refusal; the same text as the server's error event. */
export const CHAT_BUDGET_MESSAGE = "The demo's daily AI budget is used up; try again tomorrow."

/**
 * Why a chat message wasn't answered. Limits say how long to wait; anything else (a 404, an
 * error event, a broken stream) gets one generic message, with a retry next to it.
 */
export function chatErrorMessage(error: unknown): string {
  if (error instanceof ChatLimitError) {
    return error.code === 'budget_exhausted'
      ? CHAT_BUDGET_MESSAGE
      : `You've sent a lot of messages. Try again in ${waitText(error.retryAfterSeconds)}.`
  }
  if (error instanceof ConversationStateError) {
    if (error.code === 'conversation_busy') return 'The assistant is still answering, try again in a moment.'
    if (error.code === 'conversation_closed') return 'This conversation is closed.'
  }
  return GENERIC
}

/** The text a visitor sees for a failed request: what to do, not what broke. */
export function errorMessage(error: unknown): string {
  if (error instanceof RateLimitError) {
    return `Too many demo sessions from your network. Try again in ${waitText(error.retryAfterSeconds)}.`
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

/**
 * One message for every wrong tenant, email or password, so it never says which was wrong.
 * Too many attempts (R43) says how long to wait instead (R49).
 */
export function adminLoginErrorMessage(error: unknown): string {
  if (error instanceof RateLimitError) {
    return `Too many sign-in attempts. Try again in ${waitText(error.retryAfterSeconds)}.`
  }
  return error instanceof ApiError && error.status === 401
    ? 'Sign-in failed. Check your details and try again.'
    : GENERIC
}
