import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'

import { type Citation, CitationChip } from './CitationChip'

const base: Citation = {
  label: 1,
  chunk_id: 'c1',
  document_id: 'd1',
  title: 'Returns and refunds',
}

it('shows the excerpt as a tooltip that describes the chip, without heading marks', () => {
  render(<CitationChip citation={{ ...base, excerpt: '## Returns\nWithin 30 days.' }} />)

  const chip = screen.getByRole('button', { name: '[1] Returns and refunds' })
  expect(screen.getByRole('tooltip')).toHaveTextContent('Returns Within 30 days.')
  expect(chip).toHaveAccessibleDescription(/Within 30 days/)
})

it('renders a saved citation with no excerpt: the chip, no tooltip, no aria-describedby', () => {
  render(<CitationChip citation={base} />)

  const chip = screen.getByRole('button', { name: '[1] Returns and refunds' })
  expect(chip).not.toHaveAttribute('aria-describedby')
  expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
})
