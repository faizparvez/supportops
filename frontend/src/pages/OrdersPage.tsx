import { useQuery } from '@tanstack/react-query'
import {
  CheckCircle2,
  MessageCircle,
  Package,
  RotateCcw,
  Truck,
  XCircle,
  type LucideIcon,
} from 'lucide-react'
import { Link } from 'react-router'

import { UnauthorizedError } from '@/api/client'
import { fetchOrders, type Order } from '@/api/orders'
import { SessionExpired } from '@/components/SessionExpired'
import { ErrorNotice, SignedInPage } from '@/components/SignedInPage'
import { Button } from '@/components/ui/button'
import { StatusBadge, type Tone } from '@/components/ui/status-badge'

const dateFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' })
const formatDate = (iso: string) => dateFormat.format(new Date(iso))

const formatMoney = (cents: number, currency: string) =>
  new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(cents / 100)

/** Colour and icon per order status; an unknown status falls back to neutral. */
const STATUS_STYLE: Record<string, { tone: Tone; icon: LucideIcon }> = {
  delivered: { tone: 'success', icon: CheckCircle2 },
  shipped: { tone: 'info', icon: Truck },
  cancelled: { tone: 'danger', icon: XCircle },
  returned: { tone: 'warning', icon: RotateCcw },
  refunded: { tone: 'warning', icon: RotateCcw },
}

export default function OrdersPage() {
  return (
    <SignedInPage role="customer" title="My orders">
      {() => (
        <>
          {/* asChild + className: cn() lets whitespace-normal replace the button's nowrap. */}
          <Button
            asChild
            size="lg"
            className="h-auto min-h-11 w-full px-4 py-2.5 text-center text-base whitespace-normal sm:w-fit"
          >
            <Link to="/app/chat">
              <MessageCircle aria-hidden="true" />
              Ask a question about returns, delivery or sizing
            </Link>
          </Button>
          <OrderList />
        </>
      )}
    </SignedInPage>
  )
}

/** Separate from the page, so orders are only requested once the user is known to be a customer. */
function OrderList() {
  const orders = useQuery({ queryKey: ['orders'], queryFn: fetchOrders })

  if (orders.error instanceof UnauthorizedError) return <SessionExpired />
  if (orders.isError) return <ErrorNotice error={orders.error} />
  if (orders.isPending) return <p className="text-sm text-muted-foreground">Loading…</p>
  if (orders.data.length === 0) return <p>You have no orders yet.</p>
  return (
    <div className="flex flex-col gap-3">
      {orders.data.map((order) => (
        <OrderCard key={order.id} order={order} />
      ))}
    </div>
  )
}

function OrderCard({ order }: { order: Order }) {
  const style = STATUS_STYLE[order.status] ?? { tone: 'neutral' as const, icon: Package }
  return (
    <article
      aria-label={`Order ${order.order_number}`}
      className="flex flex-col gap-3 rounded-xl border border-deep/15 bg-white p-4 text-sm shadow-sm"
    >
      <div className="flex items-center justify-between gap-4">
        <h2 className="font-semibold">{order.order_number}</h2>
        <StatusBadge tone={style.tone} icon={style.icon}>
          {order.status[0].toUpperCase() + order.status.slice(1)}
        </StatusBadge>
      </div>
      <div className="flex flex-wrap gap-x-4 text-muted-foreground">
        <span>Placed {formatDate(order.placed_at)}</span>
        {order.delivered_at && <span>Delivered {formatDate(order.delivered_at)}</span>}
      </div>
      <ul className="space-y-1">
        {order.items.map((item) => (
          <li key={`${item.sku}-${item.size}`} className="flex items-center gap-2">
            <span>
              {`${item.qty} × ${item.name}${item.size ? `, size ${item.size}` : ''}`}
            </span>
            {item.final_sale && (
              <span className="rounded border px-1.5 text-xs text-muted-foreground">
                Final sale
              </span>
            )}
          </li>
        ))}
      </ul>
      <p className="border-t pt-3 text-right font-semibold tabular-nums">{formatMoney(order.total_cents, order.currency)}</p>
    </article>
  )
}
