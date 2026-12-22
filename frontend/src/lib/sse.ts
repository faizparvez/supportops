/**
 * A Server-Sent Events parser for a streamed fetch body.
 *
 * The browser's EventSource only does GET, and the chat sends a POST with a CSRF header, so the
 * SPA reads the stream itself (ADR-0014). Network chunks can end anywhere, even inside a line or
 * between the \r and \n of one line ending, so the parser keeps a buffer between calls.
 */
export function createSseParser(
  onEvent: (name: string, data: string) => void,
): (chunk: string) => void {
  let buffer = ''
  let name = ''
  let data: string[] = []

  function handleLine(line: string) {
    if (line === '') {
      // A blank line ends the event.
      if (data.length > 0) onEvent(name || 'message', data.join('\n'))
      name = ''
      data = []
      return
    }
    if (line.startsWith(':')) return // a comment: sse-starlette's keep-alive ping
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') name = value
    else if (field === 'data') data.push(value)
    // "id" and "retry" are not used by this API.
  }

  // True when the last chunk ended with \r: if the next one starts with \n, that \n is the
  // second half of the same \r\n line ending, not an empty line.
  let pendingCr = false

  return (chunk: string) => {
    buffer += chunk
    if (pendingCr && buffer.startsWith('\n')) buffer = buffer.slice(1)
    pendingCr = false
    for (;;) {
      const match = /\r\n|\r|\n/.exec(buffer)
      if (!match) return
      handleLine(buffer.slice(0, match.index))
      buffer = buffer.slice(match.index + match[0].length)
      if (match[0] === '\r' && buffer === '') pendingCr = true
    }
  }
}
