import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { MessageBubble, type Turn } from './MessageBubble'

function turnWith(text: string): Turn {
  return {
    id: 1,
    question: 'How long does standard delivery take?',
    text,
    status: 'streaming',
    citations: [],
    suggestions: [],
    humanOffer: null,
    abstained: false,
    contactShown: false,
    errorMessage: null,
    intent: null,
    steps: [],
  }
}

describe('MessageBubble', () => {
  it('shows a streamed 【n】 citation marker as [n]', () => {
    // gpt-oss-120b writes its trained 【1】 / 【1†L3-L5】 style; the server saves it as [1].
    render(
      <MessageBubble
        turn={turnWith('Standard delivery takes 3 to 5 days【1】, sometimes longer【2†L3-L5】.')}
        onTalkToPerson={() => {}}
        onRetry={() => {}}
      />,
    )

    expect(
      screen.getByText('Standard delivery takes 3 to 5 days[1], sometimes longer[2].'),
    ).toBeInTheDocument()
  })

  it('shows **bold** in an answer as strong text and markup as literal characters', () => {
    const { container } = render(
      <MessageBubble
        turn={turnWith('Order **VO-10023** is <b>delivered</b>.')}
        onTalkToPerson={() => {}}
        onRetry={() => {}}
      />,
    )

    expect(container.querySelector('strong')?.textContent).toBe('VO-10023')
    expect(container.querySelector('b')).toBeNull()
    expect(container.textContent).toContain('<b>delivered</b>')
  })
})
