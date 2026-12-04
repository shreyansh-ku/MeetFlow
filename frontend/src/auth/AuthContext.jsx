import { useCallback, useEffect, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'
import {
  getCurrentUser,
  loginWithPassword,
  logoutSession,
} from '../api/auth.js'
import { setCsrfToken, setUnauthorizedHandler } from '../api/client.js'
import {
  buildLoginRedirect,
  getRouteAccess,
  shouldClearAuthOnStatus,
} from './routeGuards.js'
import { AuthContext, useAuth } from './useAuth.js'

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  const [sessionError, setSessionError] = useState('')

  const clearAuth = useCallback(() => {
    setCsrfToken('')
    setUser(null)
  }, [])

  const refreshMe = useCallback(async () => {
    setLoading(true)
    setSessionError('')
    try {
      const data = await getCurrentUser()
      setCsrfToken(data.csrf_token)
      setUser(data.user)
      return data.user
    } catch (err) {
      if (shouldClearAuthOnStatus(err?.status)) {
        clearAuth()
      } else {
        setSessionError(err?.message || 'Unable to verify session.')
      }
      return null
    } finally {
      setLoading(false)
    }
  }, [clearAuth])

  useEffect(() => {
    let active = true
    setUnauthorizedHandler(clearAuth)
    getCurrentUser()
      .then((data) => {
        if (!active) return
        setCsrfToken(data.csrf_token)
        setUser(data.user)
        setSessionError('')
        setLoading(false)
      })
      .catch((err) => {
        if (!active) return
        if (shouldClearAuthOnStatus(err?.status)) {
          clearAuth()
          setSessionError('')
        } else {
          setSessionError(err?.message || 'Unable to verify session.')
        }
        setLoading(false)
      })
    return () => {
      active = false
      setUnauthorizedHandler(null)
    }
  }, [clearAuth])

  const login = useCallback(async (email, password) => {
    const data = await loginWithPassword(email, password)
    setCsrfToken(data.csrf_token)
    setUser(data.user)
    setSessionError('')
    return data.user
  }, [])

  const logout = useCallback(async () => {
    try {
      await logoutSession()
    } finally {
      clearAuth()
      setSessionError('')
    }
  }, [clearAuth])

  const value = {
    user,
    loading,
    sessionError,
    isAdmin: user?.role === 'admin',
    login,
    logout,
    refreshMe,
  }

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function ProtectedRoute({ children }) {
  const { user, loading, sessionError, refreshMe } = useAuth()
  const location = useLocation()
  const decision = getRouteAccess({ loading, user, error: sessionError, requireAdmin: false })

  if (decision === 'loading') {
    return (
      <div className="auth-loading-shell" role="status" aria-live="polite">
        <p>Checking session…</p>
      </div>
    )
  }
  if (decision === 'session_error') {
    return (
      <section className="page-section" aria-labelledby="session-error-title">
        <div className="notice notice-error" role="alert">
          <h1 id="session-error-title">Session check failed</h1>
          <p>{sessionError}</p>
          <p>
            <button type="button" className="button button-secondary" onClick={refreshMe}>
              Retry
            </button>
          </p>
        </div>
      </section>
    )
  }
  if (decision === 'redirect_login') {
    return <Navigate to={buildLoginRedirect(location.pathname, location.search)} replace />
  }
  return children
}

export function AdminRoute({ children }) {
  const { user, loading, sessionError, refreshMe } = useAuth()
  const location = useLocation()
  const decision = getRouteAccess({ loading, user, error: sessionError, requireAdmin: true })

  if (decision === 'loading') {
    return (
      <div className="auth-loading-shell" role="status" aria-live="polite">
        <p>Checking session…</p>
      </div>
    )
  }
  if (decision === 'session_error') {
    return (
      <section className="page-section" aria-labelledby="session-error-title">
        <div className="notice notice-error" role="alert">
          <h1 id="session-error-title">Session check failed</h1>
          <p>{sessionError}</p>
          <p>
            <button type="button" className="button button-secondary" onClick={refreshMe}>
              Retry
            </button>
          </p>
        </div>
      </section>
    )
  }
  if (decision === 'redirect_login') {
    return <Navigate to={buildLoginRedirect(location.pathname, location.search)} replace />
  }
  if (decision === 'forbidden_admin') {
    return (
      <section className="page-section" aria-labelledby="admin-only-title">
        <div className="notice notice-error" role="alert">
          <h1 id="admin-only-title" className="admin-only-heading">
            <ShieldAlert size={18} aria-hidden="true" /> Admin only
          </h1>
          <p>This settings area is restricted to workspace administrators.</p>
          <p>
            <Link className="button button-secondary" to="/meetings">
              Return to meetings
            </Link>
          </p>
        </div>
      </section>
    )
  }
  return children
}
