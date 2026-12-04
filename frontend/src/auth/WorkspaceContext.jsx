import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, Navigate, useLocation } from 'react-router-dom'
import { ShieldAlert } from 'lucide-react'
import {
  getActiveWorkspaceId,
  resolveValidWorkspace,
  setActiveWorkspaceId,
  setInvalidWorkspaceHandler,
} from '../api/client.js'
import { createWorkspace, listWorkspaces } from '../api/workspaces.js'
import {
  buildLoginRedirect,
  getWorkspaceRouteAccess,
  isWorkspaceAdminRole,
} from './routeGuards.js'
import { useAuth } from './useAuth.js'
import { WorkspaceContext, useWorkspace } from './useWorkspace.js'

export function WorkspaceProvider({ children }) {
  const { user, loading: authLoading } = useAuth()
  const [workspaces, setWorkspaces] = useState([])
  const [activeWorkspaceId, setActiveIdState] = useState(() => getActiveWorkspaceId())
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [workspaceVersion, setWorkspaceVersion] = useState(0)

  const syncResolvedWorkspaces = useCallback((list) => {
    const validList = Array.isArray(list) ? list : []
    setWorkspaces(validList)
    const preferred = getActiveWorkspaceId()
    const resolved = resolveValidWorkspace(validList, preferred)
    const nextId = resolved?.id || ''
    setActiveWorkspaceId(nextId)
    setActiveIdState(nextId)
    return resolved
  }, [])

  const loadWorkspaces = useCallback(async () => {
    if (!user) {
      return []
    }
    setLoading(true)
    setError('')
    try {
      const list = await listWorkspaces()
      syncResolvedWorkspaces(list)
      return list
    } catch (err) {
      setError(err?.message || 'Could not load workspaces.')
      return []
    } finally {
      setLoading(false)
    }
  }, [user, syncResolvedWorkspaces])

  useEffect(() => {
    if (authLoading || !user) return
    let active = true
    listWorkspaces()
      .then((list) => {
        if (!active) return
        syncResolvedWorkspaces(list)
        setError('')
        setLoading(false)
      })
      .catch((err) => {
        if (!active) return
        setError(err?.message || 'Could not load workspaces.')
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [user, authLoading, syncResolvedWorkspaces])

  useEffect(() => {
    setInvalidWorkspaceHandler(() => {
      listWorkspaces()
        .then((list) => {
          syncResolvedWorkspaces(list)
          setWorkspaceVersion((v) => v + 1)
        })
        .catch(() => {})
    })
    return () => setInvalidWorkspaceHandler(null)
  }, [syncResolvedWorkspaces])

  const effectiveWorkspaces = useMemo(() => (user ? workspaces : []), [user, workspaces])
  const effectiveLoading = Boolean(user) && loading
  const effectiveError = user ? error : ''
  const activeWorkspace = resolveValidWorkspace(effectiveWorkspaces, activeWorkspaceId)
  const workspaceRole = activeWorkspace?.role || null
  const isWorkspaceAdmin = isWorkspaceAdminRole(activeWorkspace)

  const switchWorkspace = useCallback(
    (nextId) => {
      if (!nextId) return
      const target = effectiveWorkspaces.find((ws) => ws.id === nextId)
      if (!target) return
      setActiveWorkspaceId(target.id)
      setActiveIdState(target.id)
      setWorkspaceVersion((v) => v + 1)
    },
    [effectiveWorkspaces],
  )

  const createAndSwitchWorkspace = useCallback(async (name) => {
    const created = await createWorkspace(name)
    setWorkspaces((prev) => [...prev, created])
    setActiveWorkspaceId(created.id)
    setActiveIdState(created.id)
    setWorkspaceVersion((v) => v + 1)
    return created
  }, [])

  const value = {
    workspaces: effectiveWorkspaces,
    activeWorkspace,
    activeWorkspaceId: activeWorkspace?.id || activeWorkspaceId,
    workspaceRole,
    isWorkspaceAdmin,
    loading: effectiveLoading,
    error: effectiveError,
    workspaceVersion,
    switchWorkspace,
    createAndSwitchWorkspace,
    refreshWorkspaces: loadWorkspaces,
  }

  return <WorkspaceContext.Provider value={value}>{children}</WorkspaceContext.Provider>
}

export function WorkspaceAdminRoute({ children }) {
  const { user, loading: authLoading, sessionError, refreshMe } = useAuth()
  const { activeWorkspace, loading: workspaceLoading } = useWorkspace()
  const location = useLocation()

  const decision = getWorkspaceRouteAccess({
    authLoading,
    workspaceLoading,
    user,
    activeWorkspace,
    error: sessionError,
    requireWorkspaceAdmin: true,
  })

  if (decision === 'loading') {
    return (
      <div className="auth-loading-shell" role="status" aria-live="polite">
        <div className="skeleton-stack" aria-hidden="true">
          <div className="skeleton-line skeleton-title" />
          <div className="skeleton-line" />
        </div>
        <span className="sr-only">Checking workspace access…</span>
      </div>
    )
  }
  if (decision === 'session_error') {
    return (
      <section className="page-section" aria-labelledby="ws-session-error-title">
        <div className="notice notice-error" role="alert">
          <h1 id="ws-session-error-title">Session check failed</h1>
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
      <section className="page-section" aria-labelledby="ws-admin-only-title">
        <div className="notice notice-error" role="alert">
          <h1 id="ws-admin-only-title" className="admin-only-heading">
            <ShieldAlert size={18} aria-hidden="true" /> Admin only
          </h1>
          <p>This settings area is restricted to workspace owners and administrators.</p>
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
