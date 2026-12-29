/** The admin activity log. Mirrors backend/src/supportops/api/activity.py. */

import { apiGet } from './client'

export interface ActivityRow {
  id: string
  created_at: string
  tool_name: string
  status: 'ok' | 'refused' | 'error' | string
  result_summary: string
  latency_ms: number
  /** The only argument the server shows; null when the call had none. */
  order_number: string | null
}

export const fetchActivity = () => apiGet<ActivityRow[]>('/admin/activity')
