import { describe, expect, it } from 'vitest'

import { createSseParser } from './sse'

/** Feed the chunks in order; return every (event, data) pair the parser dispatched. */
function parse(...chunks: string[]): [string, string][] {
  const events: [string, string][] = []
  const feed = createSseParser((name, data) => events.push([name, data]))
  for (const chunk of chunks) feed(chunk)
  return events
}

describe('createSseParser', () => {
  it('joins an event split mid-line across chunks', () => {
    expect(parse('event: tok', 'en\r\ndata: {"te', 'xt":"Hi"}\r\n', '\r\n')).toEqual([
      ['token', '{"text":"Hi"}'],
    ])
  })

  it('dispatches several events from one chunk, in order', () => {
    const chunk = 'event: token\ndata: 1\n\nevent: token\ndata: 2\n\nevent: done\ndata: 3\n\n'

    expect(parse(chunk)).toEqual([
      ['token', '1'],
      ['token', '2'],
      ['done', '3'],
    ])
  })

  it.each([
    ['\\r\\n', '\r\n'],
    ['\\n', '\n'],
    ['\\r', '\r'],
  ])('accepts %s line endings', (_, eol) => {
    expect(parse(`event: token${eol}data: x${eol}${eol}`)).toEqual([['token', 'x']])
  })

  it('does not split a \\r\\n that arrives in two chunks into two lines', () => {
    expect(parse('event: token\r', '\ndata: x\r', '\n\r', '\n')).toEqual([['token', 'x']])
  })

  it('joins multi-line data with newlines', () => {
    expect(parse('event: token\ndata: first\ndata: second\n\n')).toEqual([
      ['token', 'first\nsecond'],
    ])
  })

  it('ignores comment lines such as keep-alive pings', () => {
    expect(parse(': ping - 2026-12-22 15:30:00\r\n\r\nevent: done\r\ndata: {}\r\n\r\n')).toEqual([
      ['done', '{}'],
    ])
  })

  it('defaults the event name to "message" and strips one leading space only', () => {
    expect(parse('data:  two spaces\n\n')).toEqual([['message', ' two spaces']])
  })

  it('waits for the blank line before dispatching', () => {
    expect(parse('event: token\ndata: x\n')).toEqual([])
  })
})
