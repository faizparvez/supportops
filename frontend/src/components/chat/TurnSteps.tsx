import type { ReactNode } from 'react'
import { Check, CircleAlert, Clock } from 'lucide-react'

import type { Step } from '@/api/chat'

import type { Turn } from './MessageBubble'

const INTENT_LABELS: Record<string, string> = {
  question: 'policy question',
  order: 'order question',
  refund: 'refund request',
  complaint: 'complaint',
  human: 'asked for a person',
}

/** The words for one tool step. Neutral where the outcome is ambiguous (see request_refund). */
function stepLabel(step: Step): { text: string; problem: boolean } {
  if (step.status === 'error') return { text: "Couldn't complete this step", problem: true }
  switch (step.name) {
    case 'lookup_order':
      return { text: 'Looked up the order', problem: false }
    case 'list_orders':
      return { text: 'Checked your orders', problem: false }
    case 'create_ticket':
      return { text: 'Created a support ticket', problem: false }
    case 'execute_mock_refund':
      return step.status === 'ok'
        ? { text: 'Refund completed (demo)', problem: false }
        : { text: 'Refund not completed', problem: true }
    case 'request_refund':
      // "ok" also covers "order not found", so the ok wording claims nothing about the result.
      return step.status === 'refused'
        ? { text: 'Refund rules not met', problem: true }
        : { text: 'Checked the refund request', problem: false }
    default:
      return { text: "Couldn't complete this step", problem: true }
  }
}

/** Identical steps in a row (two order lookups) read as one. */
function mergeRepeats(steps: Step[]): Step[] {
  return steps.filter(
    (step, i) => i === 0 || step.name !== steps[i - 1].name || step.status !== steps[i - 1].status,
  )
}

function liveText(intent: string | null): string {
  if (intent === null) return 'Reading your message...'
  if (intent === 'question') return 'Searching the policies...'
  if (intent === 'order') return 'Checking your orders...'
  return 'Working on it...'
}

function Row({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return (
    <li className="flex items-center gap-1.5">
      {icon}
      {children}
    </li>
  )
}

const iconClass = 'size-3.5 shrink-0'
const okIcon = `${iconClass} text-primary`
const problemIcon = `${iconClass} text-warning`

interface Props {
  turn: Turn
  /** True when this is the last turn and the conversation waits for an admin. */
  awaitingApproval: boolean
}

/**
 * What the assistant really did for this turn, above the answer: how the message was
 * understood, which tools ran and how each ended. It shows only steps that happened, never
 * graph node names. While streaming, the last row is the live status.
 */
export function TurnSteps({ turn, awaitingApproval }: Props) {
  const rows: ReactNode[] = []
  if (turn.intent !== null && turn.intent in INTENT_LABELS) {
    rows.push(
      <Row key="intent" icon={<Check aria-hidden="true" className={okIcon} />}>
        Understood: {INTENT_LABELS[turn.intent]}
      </Row>,
    )
  }
  mergeRepeats(turn.steps).forEach((step, i) => {
    const { text, problem } = stepLabel(step)
    const Icon = problem ? CircleAlert : Check
    const className = problem ? problemIcon : okIcon
    rows.push(
      <Row key={`step-${i}`} icon={<Icon aria-hidden="true" className={className} />}>
        {text}
      </Row>,
    )
  })
  if (turn.status === 'done' && !turn.abstained && turn.citations.length > 0) {
    rows.push(
      <Row key="found" icon={<Check aria-hidden="true" className={okIcon} />}>
        Found the answer in our policies
      </Row>,
    )
  }
  if (awaitingApproval) {
    rows.push(
      <li key="approval" className="flex items-center gap-1.5 font-medium text-warning">
        <Clock aria-hidden="true" className={problemIcon} />
        Waiting for our team's approval
      </li>,
    )
  }
  if (turn.status === 'streaming') {
    rows.push(
      <li key="live" className="flex items-center gap-1.5">
        <span
          aria-hidden="true"
          className="size-1.5 shrink-0 animate-pulse rounded-full bg-muted-foreground motion-reduce:animate-none"
        />
        <span role="status">{liveText(turn.intent)}</span>
      </li>,
    )
  }
  if (rows.length === 0) return null
  return (
    <ol
      aria-label="What the assistant did"
      className={`flex flex-col gap-1 text-xs font-medium text-foreground/80 ${
        turn.text ? 'border-b border-deep/10 pb-2' : ''
      }`}
    >
      {rows}
    </ol>
  )
}
