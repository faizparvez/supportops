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
})
