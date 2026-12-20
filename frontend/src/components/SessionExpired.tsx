import { Navigate } from 'react-router'

/** Render this when the API answers 401. The login page forgets the old session's data. */
export function SessionExpired() {
  return <Navigate to="/app/login" replace state={{ expired: true }} />
}
