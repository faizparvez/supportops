import { act, cleanup, fireEvent, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import { LANDING_DESCRIPTION, LANDING_TITLE } from '@/pages/LandingPage'
import { stubApi } from '@/test/api'
import { renderApp } from '@/test/render'

/** Advance one frame at a time: each frame's timer is set by an effect after the render. */
function tick(...frames: number[]) {
  for (const ms of frames) act(() => vi.advanceTimersByTime(ms))
}

function stubMotion(reduce: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: reduce && query.includes('reduce'),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }))
}

const inbox = () => screen.getByRole('figure', { name: /Support inbox/ })

beforeEach(() => {
  stubApi({})
  stubMotion(false)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('has one h1, section headings, and the calls to action', () => {
  renderApp('/app')

  expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(
    'An AI agent that handles your customer support.',
  )
  expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
    'Support teams answer the same questions all day.',
    'What your AI agent does',
    'How your business uses it',
    'You stay in control',
    'Under the hood',
    'Try it as a customer, then as the admin',
  ])
  const demo = screen.getAllByRole('link', { name: /Try the live demo/ })
  expect(demo.length).toBeGreaterThan(1)
  demo.forEach((link) => expect(link).toHaveAttribute('href', '/app/login'))
  expect(screen.getByRole('link', { name: 'See how it works' })).toHaveAttribute('href', '#how')
  for (const [name, id] of [['What it does', '#jobs'], ['How it works', '#how'], ['Control', '#control'], ['Under the hood', '#hood']]) {
    expect(within(screen.getByRole('navigation', { name: 'Page sections' })).getByRole('link', { name })).toHaveAttribute('href', id)
  }
  expect(screen.queryByRole('link', { name: 'View code' })).not.toBeInTheDocument()
  const footer = within(screen.getByRole('contentinfo'))
  expect(footer.getByRole('link', { name: 'GitHub' })).toHaveAttribute('href', 'https://github.com/faizparvez/supportops')
  expect(footer.getByRole('link', { name: 'Faiz Parvez' })).toHaveAttribute('href', 'https://github.com/faizparvez')
})

it('says portfolio demo once, under the hero buttons', () => {
  renderApp('/app')

  expect(screen.getAllByText(/Portfolio demo with a fictional store\. Refunds are mock\./)).toHaveLength(1)
  expect(screen.getByRole('contentinfo')).not.toHaveTextContent(/portfolio demo/i)
})

it('sets the page title and meta description, and restores them on leaving', () => {
  document.title = 'before'
  renderApp('/app')

  expect(document.title).toBe(LANDING_TITLE)
  expect(document.querySelector('meta[name="description"]')).toHaveAttribute(
    'content',
    LANDING_DESCRIPTION,
  )
  cleanup()
  expect(document.title).toBe('before')
})

it('plays the inbox: messages arrive, the refund waits for approval, then is approved', () => {
  vi.useFakeTimers()
  renderApp('/app')
  const view = within(inbox())

  expect(view.getByText('Example')).toBeInTheDocument()
  expect(view.getByText('How long does delivery take?')).toBeVisible()
  expect(view.getByText(/Standard delivery takes/)).toBeVisible()
  expect(view.getAllByText('Answered')[0]).toBeVisible()
  expect(view.getByText('Where is my order VO-10026?')).not.toBeVisible()

  tick(1800, 1100, 900, 1100)
  expect(view.getByText('Order found')).toBeVisible()
  expect(view.getByText('Needs your approval')).toBeVisible()
  expect(view.getByText('Refund approved')).not.toBeVisible()
  expect(view.getByText('Passed to a person')).not.toBeVisible()

  tick(3000)
  expect(view.getByText('Refund approved')).toBeVisible()
  expect(view.getByText('Needs your approval')).not.toBeVisible()

  tick(1600, 1100, 900, 1100)
  expect(view.getByText('Passed to a person')).toBeVisible()
})

it('shows no graph node names in the inbox', () => {
  renderApp('/app')

  expect(inbox().textContent).not.toMatch(/classify_intent|refund_policy|approval_gate|_/)
})

it('can be paused and played', () => {
  vi.useFakeTimers()
  renderApp('/app')
  const answer = () => within(inbox()).getByText(/It has shipped and is on its way/)

  fireEvent.click(screen.getByRole('button', { name: 'Pause the example' }))
  tick(20_000)
  expect(answer()).not.toBeVisible()

  fireEvent.click(screen.getByRole('button', { name: 'Play the example' }))
  tick(1800, 1100)
  expect(answer()).toBeVisible()
})

it('starts paused on the finished inbox when the visitor prefers reduced motion', () => {
  vi.useFakeTimers()
  stubMotion(true)
  renderApp('/app')
  const view = within(inbox())

  expect(screen.getByRole('button', { name: 'Play the example' })).toBeInTheDocument()
  expect(view.getByText('Refund approved')).toBeVisible()
  expect(view.getByText('Passed to a person')).toBeVisible()
  tick(30_000)
  expect(view.getByText('Refund approved')).toBeVisible()
})

it('shows the same refund by hand and with SupportOps, with no statistics', () => {
  renderApp('/app')
  const problem = screen.getByRole('region', {
    name: 'Support teams answer the same questions all day.',
  })

  expect(within(problem).getByRole('heading', { name: 'By hand today' })).toBeInTheDocument()
  expect(within(problem).getByRole('heading', { name: 'With SupportOps' })).toBeInTheDocument()
  expect(within(problem).getAllByRole('list')).toHaveLength(2)
  expect(within(problem).getAllByRole('listitem')).toHaveLength(8)
  expect(within(problem).getByText('You approve or reject')).toBeInTheDocument()
  expect(problem.textContent).not.toMatch(/\d+\s?%/)
})

it('shows only the README results, with their caveats', () => {
  renderApp('/app')
  const proof = screen.getByRole('region', { name: 'Under the hood' })

  for (const value of ['0.966', '24 of 24', '0 in 261', '1807']) {
    expect(within(proof).getByText(value)).toBeInTheDocument()
  }
  expect(within(proof).getByText(/A scripted model stands in for the LLM/)).toBeInTheDocument()
  expect(within(proof).getByText(/top 5 results for 96\.6% of questions/)).toBeInTheDocument()
  expect(within(proof).getByText('recall@5')).toBeInTheDocument()
})

it('claims no features it lacks', () => {
  renderApp('/app')

  expect(screen.getByText(/Refunds are mock/)).toBeInTheDocument()
  expect(screen.getByText(/Uploads are off in the public demo/)).toBeInTheDocument()
  expect(document.body.textContent ?? '').not.toMatch(/PII|prompt.injection|testimonial|integrat/i)
})
