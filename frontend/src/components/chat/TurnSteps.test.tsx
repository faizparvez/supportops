import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { TurnSteps } from './TurnSteps'
import type { Turn } from './MessageBubble'

function turnWith(fields: Partial<Turn>): Turn {
  return {
    id: 1,
    question: 'Q',
    text: '',
    status: 'done',
    citations: [],
    suggestions: [],
    humanOffer: null,
    abstained: false,
    contactShown: false,
    errorMessage: null,
    intent: null,
    steps: [],
    ...fields,
  }
}

const rows = () => screen.queryAllByRole('listitem').map((row) => row.textContent)

describe('TurnSteps', () => {
  it('names the intent the way a customer would say it', () => {
    const cases: [string, string][] = [
      ['question', 'Understood: policy question'],
      ['order', 'Understood: order question'],
      ['refund', 'Understood: refund request'],
      ['complaint', 'Understood: complaint'],
      ['human', 'Understood: asked for a person'],
    ]
    for (const [intent, label] of cases) {
      const { unmount } = render(<TurnSteps turn={turnWith({ intent })} awaitingApproval={false} />)
      expect(rows()).toEqual([label])
      unmount()
    }
  })

  it('shows nothing for the "other" intent or when nothing happened', () => {
    const { container } = render(
      <TurnSteps turn={turnWith({ intent: 'other' })} awaitingApproval={false} />,
    )
    expect(container).toBeEmptyDOMElement()
  })

  it('words each tool step and merges identical steps in a row', () => {
    render(
      <TurnSteps
        awaitingApproval={false}
        turn={turnWith({
          steps: [
            { name: 'lookup_order', status: 'ok' },
            { name: 'lookup_order', status: 'ok' },
            { name: 'list_orders', status: 'ok' },
            { name: 'create_ticket', status: 'ok' },
            { name: 'request_refund', status: 'ok' },
            { name: 'execute_mock_refund', status: 'ok' },
            { name: 'lookup_order', status: 'ok' },
          ],
        })}
      />,
    )

    expect(rows()).toEqual([
      'Looked up the order',
      'Checked your orders',
      'Created a support ticket',
      'Checked the refund request',
      'Refund completed (demo)',
      'Looked up the order',
    ])
  })

  it('says a refund that did not execute was not completed', () => {
    render(
      <TurnSteps
        awaitingApproval={false}
        turn={turnWith({ steps: [{ name: 'execute_mock_refund', status: 'refused' }] })}
      />,
    )

    expect(rows()).toEqual(['Refund not completed'])
  })

  it('says a refused refund broke the rules, and an error could not finish', () => {
    render(
      <TurnSteps
        awaitingApproval={false}
        turn={turnWith({
          steps: [
            { name: 'request_refund', status: 'refused' },
            { name: 'lookup_order', status: 'error' },
          ],
        })}
      />,
    )

    expect(rows()).toEqual(['Refund rules not met', "Couldn't complete this step"])
  })

  it('shows the policy step only for a finished answer that kept its citations', () => {
    const citation = { label: 1, chunk_id: 'c', document_id: 'd', title: 'T', excerpt: 'E' }
    const found = "Found the answer in our policies"
    const { rerender } = render(
      <TurnSteps turn={turnWith({ citations: [citation] })} awaitingApproval={false} />,
    )
    expect(rows()).toEqual([found])

    rerender(<TurnSteps turn={turnWith({ citations: [citation], abstained: true })} awaitingApproval={false} />)
    expect(rows()).toEqual([])

    rerender(<TurnSteps turn={turnWith({ citations: [citation], status: 'streaming' })} awaitingApproval={false} />)
    expect(rows()).not.toContain(found)
  })

  it('ends with the approval row while the conversation waits', () => {
    render(
      <TurnSteps
        awaitingApproval
        turn={turnWith({ intent: 'refund', steps: [{ name: 'request_refund', status: 'ok' }] })}
      />,
    )

    expect(rows()).toEqual([
      'Understood: refund request',
      'Checked the refund request',
      "Waiting for our team's approval",
    ])
  })

  it('shows a live status row while streaming that follows the intent', () => {
    const { rerender } = render(<TurnSteps turn={turnWith({ status: 'streaming' })} awaitingApproval={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('Reading your message...')

    rerender(<TurnSteps turn={turnWith({ status: 'streaming', intent: 'question' })} awaitingApproval={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('Searching the policies...')

    rerender(<TurnSteps turn={turnWith({ status: 'streaming', intent: 'order' })} awaitingApproval={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('Checking your orders...')

    rerender(<TurnSteps turn={turnWith({ status: 'streaming', intent: 'complaint' })} awaitingApproval={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('Working on it...')
  })
})
