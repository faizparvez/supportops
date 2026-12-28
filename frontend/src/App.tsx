import { Navigate, Route, Routes } from 'react-router'

import AdminPage from '@/pages/AdminPage'
import ChatPage from '@/pages/ChatPage'
import LandingPage from '@/pages/LandingPage'
import LoginPage from '@/pages/LoginPage'
import OrdersPage from '@/pages/OrdersPage'

/** Pages live under /app, so no page URL can collide with an API path such as /orders (R36). */
export default function App() {
  return (
    <Routes>
      <Route path="/app" element={<LandingPage />} />
      <Route path="/app/login" element={<LoginPage />} />
      <Route path="/app/orders" element={<OrdersPage />} />
      <Route path="/app/chat" element={<ChatPage />} />
      <Route path="/app/admin" element={<AdminPage />} />
      <Route path="*" element={<Navigate to="/app/login" replace />} />
    </Routes>
  )
}
