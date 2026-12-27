import { render, screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'

import { AgentSteps } from './AgentSteps'

it('lists every step in order with its state written out', () => {
  render(
    <AgentSteps
      aria-label="steps"
      steps={[
        { id: 'refund_policy', label: 'Check the refund policy', state: 'done', detail: '5 of 5 rules passed' },
        { id: 'approval_gate', label: 'Wait for a human to decide', state: 'paused', detail: 'The graph is paused' },
        { id: 'execute_mock_refund', label: 'Issue the mock refund', state: 'pending', detail: 'hidden until started' },
      ]}
    />,
  )

  const items = within(screen.getByRole('list', { name: 'steps' })).getAllByRole('listitem')
  expect(items).toHaveLength(3)
  expect(items[0]).toHaveTextContent('Check the refund policy (done)')
  expect(items[0]).toHaveTextContent('5 of 5 rules passed')
  expect(items[1]).toHaveTextContent('(waiting)')
  expect(items[2]).toHaveTextContent('(not started)')
  expect(items[2]).not.toHaveTextContent('hidden until started')
})
