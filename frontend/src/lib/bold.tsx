import type { ReactNode } from 'react'

// Two asterisks, text with no asterisk in it, two asterisks. A stray ** has no partner, so it
// does not match and stays in the text.
const BOLD = /\*\*([^*]+)\*\*/g

/**
 * Turns **x** in an answer into <strong>x</strong>, and nothing else.
 *
 * The answer comes from a model, so it is never set as HTML: this builds React elements (only
 * `strong`) and text nodes, and React escapes the text.
 * A tag in the answer therefore shows as the characters it is made of (R48, R15).
 */
export function renderBold(text: string): ReactNode[] {
  const parts: ReactNode[] = []
  let last = 0
  for (const match of text.matchAll(BOLD)) {
    if (match.index > last) parts.push(text.slice(last, match.index))
    parts.push(<strong key={match.index}>{match[1]}</strong>)
    last = match.index + match[0].length
  }
  if (last < text.length) parts.push(text.slice(last))
  return parts
}
