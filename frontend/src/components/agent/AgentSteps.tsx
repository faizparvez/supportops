import { Check, Circle, CircleDot, Clock, X, type LucideIcon } from 'lucide-react'
import { cn } from 'cn'

export type StepState = 'pending' | 'active' | 'done' | 'paused' | 'refused'

export interface AgentStep {
  /** Stable key. For real runs this is the graph node name, e.g. `refund_policy`. */
  id: string
  label: string
  state: StepState
  /** One short line of what happened. Shown once the step has started. */
  detail?: string
}

const STATE_VIEW: Record<StepState, { icon: LucideIcon; tone: string; text: string }> = {
  pending: { icon: Circle, tone: 'text-muted-foreground/60', text: 'not started' },
  active: { icon: CircleDot, tone: 'text-primary', text: 'running' },
  done: { icon: Check, tone: 'text-success', text: 'done' },
  paused: { icon: Clock, tone: 'text-warning', text: 'waiting' },
  refused: { icon: X, tone: 'text-danger', text: 'stopped' },
}

/**
 * The steps the agent takes for one message, as an ordered list. Every row keeps the same height
 * in every state, so a run that fills in step by step never moves the page. The state is
 * written out for screen readers; colour and icon are only a second signal.
 */
export function AgentSteps({
  steps,
  className,
  ...rest
}: { steps: AgentStep[]; className?: string } & React.AriaAttributes) {
  return (
    <ol className={cn('flex flex-col', className)} {...rest}>
      {steps.map((step) => {
        const view = STATE_VIEW[step.state]
        const Icon = view.icon
        const started = step.state !== 'pending'
        return (
          <li
            key={step.id}
            data-state={step.state}
            className="flex min-h-[4.25rem] items-start gap-2.5 border-b border-border/70 py-2 last:border-b-0"
          >
            <Icon
              aria-hidden="true"
              className={cn(
                'mt-0.5 size-4 shrink-0',
                view.tone,
                step.state === 'active' && 'motion-safe:animate-pulse',
              )}
            />
            <span className="min-w-0">
              <span
                className={cn(
                  'block text-sm leading-5 font-medium',
                  !started && 'text-muted-foreground',
                )}
              >
                {step.label}
                <span className="sr-only"> ({view.text})</span>
              </span>
              <code className="block font-mono text-[0.7rem] leading-4 text-muted-foreground">
                {step.id}
              </code>
              <span className="block min-h-4 text-xs leading-4 text-muted-foreground">
                {started && step.detail}
              </span>
            </span>
          </li>
        )
      })}
    </ol>
  )
}
