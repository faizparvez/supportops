/** The signed-in customer's orders. Mirrors backend/src/supportops/api/orders.py. */

import { apiGet } from './client'

export interface OrderItem {
  sku: string
  name: string
  size: string | null
  qty: number
  price_cents: number
  final_sale: boolean
}

export interface Order {
  id: string
  order_number: string
  status: string
  placed_at: string
  delivered_at: string | null
  total_cents: number
  currency: string
  items: OrderItem[]
}

export const fetchOrders = () => apiGet<Order[]>('/orders')
