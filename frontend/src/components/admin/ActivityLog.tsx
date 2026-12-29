import { useQuery } from '@tanstack/react-query'
import { CircleAlert, CircleCheck, CircleX, type LucideIcon } from 'lucide-react'

import { type ActivityRow, fetchActivity } from '@/api/activity'
import { UnauthorizedError } from '@/api/client'
import { stepLabel } from '@/components/chat/stepLabel'
import { SessionExpired } from '@/components/SessionExpired'
import { ErrorNotice } from '@/components/SignedInPage'
import { StatusBadge, type Tone } from '@/components/ui/status-badge'

const BADGES: Record<string, { tone: Tone; icon: LucideIcon; text: string }> = {
  ok: { tone: 'success', icon: CircleCheck, text: 'ok' },
  refused: { tone: 'warning', icon: CircleAlert, text: 'refused' },
  error: { tone: 'danger', icon: CircleX, text: 'error' },
}

const formatTime = (iso: string) =>
  new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' }).format(
    new Date(iso),
  )

/**
 * What the agent did, newest first: one card per tool call. The summary comes from the server
 * and is rendered as text, never HTML.
 */
export function ActivityLog() {
  const activity = useQuery({ queryKey: ['activity'], queryFn: fetchActivity })

  if (activity.error instanceof UnauthorizedError) return <SessionExpired />
  if (activity.isError) return <ErrorNotice error={activity.error} />
  if (activity.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>
  if (activity.data.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-deep/25 bg-white p-4 text-sm text-muted-foreground">
        No agent activity yet. Ask something in the chat.
      </p>
    )
  }
  return (
    <ul className="flex min-w-0 flex-col gap-3">
      {activity.data.map((row) => (
        <ActivityItem key={row.id} row={row} />
      ))}
    </ul>
  )
}

function ActivityItem({ row }: { row: ActivityRow }) {
  const badge = BADGES[row.status] ?? { tone: 'neutral' as Tone, icon: CircleAlert, text: row.status }
  const label = stepLabel({ name: row.tool_name, status: row.status }).text
  return (
    <li className="flex w-full min-w-0 flex-col gap-1 rounded-xl border border-deep/15 bg-white p-4 text-sm shadow-sm">
      <div className="flex w-full min-w-0 items-start justify-between gap-2">
        <span className="min-w-0 flex-1 break-words font-semibold">
          {label}
          {row.order_number && (
            <span className="font-normal text-muted-foreground">
              {' · '}
              <span className="whitespace-nowrap">{row.order_number}</span>
            </span>
          )}
        </span>
        <StatusBadge tone={badge.tone} icon={badge.icon} className="shrink-0">
          {badge.text}
        </StatusBadge>
      </div>
      <p className="min-w-0 break-words text-foreground/80">{row.result_summary}</p>
      <p className="text-xs text-muted-foreground">
        <time dateTime={row.created_at}>{formatTime(row.created_at)}</time> · {row.latency_ms} ms
      </p>
    </li>
  )
}
