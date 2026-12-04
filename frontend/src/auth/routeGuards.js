export function sanitizeNextPath(rawNext) {
  if (!rawNext || typeof rawNext !== 'string') return '/meetings'
  let decoded = rawNext
  try {
    decoded = decodeURIComponent(rawNext)
  } catch {
    return '/meetings'
  }
  for (const candidate of [rawNext, decoded]) {
    if (
      candidate.includes('\\') ||
      candidate.includes('\r') ||
      candidate.includes('\n') ||
      candidate.includes('\0') ||
      !candidate.startsWith('/') ||
      candidate.startsWith('//') ||
      /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(candidate)
    ) {
      return '/meetings'
    }
  }
  if (rawNext === '/login' || rawNext.startsWith('/login?')) {
    return '/meetings'
  }
  return rawNext
}

export function buildLoginRedirect(pathname, search = '') {
  if (pathname === '/login') return '/login'
  const next = `${pathname || '/'}${search || ''}`
  return `/login?next=${encodeURIComponent(next)}`
}

export function getRouteAccess({ loading, user, error = null, requireAdmin = false }) {
  if (loading) return 'loading'
  if (error) return 'session_error'
  if (!user) return 'redirect_login'
  if (requireAdmin && user.role !== 'admin') return 'forbidden_admin'
  return 'allow'
}

export function shouldClearAuthOnStatus(status) {
  return status === 401
}

export function canAccessNavItem(user, adminOnly = false) {
  if (!user) return false
  if (adminOnly) return user.role === 'admin'
  return true
}

export function isWorkspaceAdminRole(workspace) {
  const role = workspace?.role
  return role === 'owner' || role === 'admin'
}

export function canAccessWorkspaceNavItem(user, workspace, access = 'all') {
  if (!user) return false
  if (access === 'workspace_admin') return isWorkspaceAdminRole(workspace)
  if (access === 'global_admin') return user.role === 'admin'
  return true
}

export function getWorkspaceRouteAccess({
  authLoading = false,
  workspaceLoading = false,
  user = null,
  activeWorkspace = null,
  error = null,
  requireWorkspaceAdmin = false,
  requireGlobalAdmin = false,
}) {
  if (authLoading) return 'loading'
  if (error) return 'session_error'
  if (!user) return 'redirect_login'
  if (requireGlobalAdmin && user.role !== 'admin') return 'forbidden_admin'
  if (requireWorkspaceAdmin) {
    if (workspaceLoading) return 'loading'
    if (!isWorkspaceAdminRole(activeWorkspace)) return 'forbidden_admin'
  }
  return 'allow'
}

const LOGIN_ERROR_MESSAGES = {
  state_cookie_missing:
    'Sign-in session cookie was missing. Enable cookies and start sign-in from this page.',
  state_mismatch:
    'Sign-in state check failed or expired. Please try signing in again.',
  token_exchange_failed:
    'Could not complete Google sign-in with the authorization code. Please try again.',
  id_token_invalid:
    'Google identity verification failed. Please try signing in again.',
  email_unverified:
    'Your Google account email is not verified. Verify it with Google and try again.',
  not_invited:
    'Not invited: your Google account is not on the workspace invite list. Ask an administrator to invite your email.',
  oauth_failed:
    'Google sign-in could not be completed. Please try again.',
}

export function getLoginErrorMessage(code) {
  if (!code) return ''
  return LOGIN_ERROR_MESSAGES[code] || LOGIN_ERROR_MESSAGES.oauth_failed
}

const PUBLIC_ROUTES = new Set(['/', '/login'])

export function isPublicRoute(pathname) {
  return PUBLIC_ROUTES.has(pathname || '/')
}

export function getLandingActions(user) {
  if (user) {
    return [{ label: 'Open workspace', to: '/meetings', variant: 'primary' }]
  }
  return [
    {
      label: 'Create meeting',
      to: `/login?next=${encodeURIComponent('/meetings/new')}`,
      variant: 'primary',
    },
    {
      label: 'Open workspace',
      to: `/login?next=${encodeURIComponent('/meetings')}`,
      variant: 'secondary',
    },
  ]
}

export function getLoginRedirectTarget(user, rawNext) {
  if (!user) return null
  return sanitizeNextPath(rawNext)
}
