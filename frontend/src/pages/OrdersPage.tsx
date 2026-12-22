import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'

import { UnauthorizedError } from '@/api/client'
import { fetchOrders, type Order } from '@/api/orders'
import { SessionExpired } from '@/components/SessionExpired'
import { ErrorNotice, SignedInPage } from '@/components/SignedInPage'

const dateFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' })
const formatDate = (iso: string) => dateFormat.format(new Date(iso))

const formatMoney = (cents: number, currency: string) =>
  new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(cents / 100)

export default function OrdersPage() {
  return (
    <SignedInPage role="customer" title="My orders">
      {() => (
        <>
          <Link to="/app/chat" className="text-sm underline">
            Ask a question about returns, delivery or sizing
          </Link>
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
  return (
    <article
      aria-label={`Order ${order.order_number}`}
      className="flex flex-col gap-3 rounded-lg border p-4 text-sm"
    >
      <div className="flex items-center justify-between gap-4">
        <h2 className="font-medium">{order.order_number}</h2>
        <span className="rounded-full bg-muted px-2.5 py-0.5 text-xs">
          {order.status[0].toUpperCase() + order.status.slice(1)}
        </span>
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
      <p className="text-right font-medium">{formatMoney(order.total_cents, order.currency)}</p>
    </article>
  )
}
