/** Session calls. Mirrors backend/src/supportops/api/auth.py and demo.py. */

import { apiGet, apiPost } from './client'

export type Role = 'admin' | 'customer'

export interface UserInfo {
  role: Role
  tenant_name: string
  is_demo: boolean
  expires_at: string | null
  /** Whether to offer the upload form. The server still checks it on every upload. */
  can_upload: boolean
  /** A demo admin who came from a customer chat: offer "Back to my chat". */
  can_return_to_customer: boolean
}

export interface AdminCredentials {
  tenant: string
  email: string
  password: string
}

export const tryAsCustomer = () => apiPost<UserInfo>('/demo/customer')
export const tryAsAdmin = () => apiPost<UserInfo>('/demo/admin')
export const logout = () => apiPost<void>('/auth/logout')
export const fetchMe = () => apiGet<UserInfo>('/auth/me')
export const adminLogin = (credentials: AdminCredentials) =>
  apiPost<UserInfo>('/auth/login', { json: credentials })
export const backToCustomer = () => apiPost<UserInfo>('/demo/back-to-customer')
