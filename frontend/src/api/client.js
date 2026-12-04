const STATE_CHANGING_METHODS = new Set(['POST', 'PATCH', 'PUT', 'DELETE'])
const WORKSPACE_STORAGE_KEY = 'meetflow_workspace_id'

let inMemoryCsrfToken = ''
let inMemoryWorkspaceId = ''
let unauthorizedHandler = null
let invalidWorkspaceHandler = null

export function setCsrfToken(token) {
  inMemoryCsrfToken = token || ''
}

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = typeof handler === 'function' ? handler : null
}

export function setInvalidWorkspaceHandler(handler) {
  invalidWorkspaceHandler = typeof handler === 'function' ? handler : null
}

export function getActiveWorkspaceId() {
  if (inMemoryWorkspaceId) return inMemoryWorkspaceId
  if (typeof window !== 'undefined' && window.localStorage) {
    try {
      const stored = window.localStorage.getItem(WORKSPACE_STORAGE_KEY) || ''
      if (stored) {
        inMemoryWorkspaceId = stored
        return stored
      }
    } catch {
      // Ignore storage restrictions
    }
  }
  return ''
}

export function setActiveWorkspaceId(workspaceId) {
  const normalized = workspaceId ? String(workspaceId).trim() : ''
  inMemoryWorkspaceId = normalized
  if (typeof window !== 'undefined' && window.localStorage) {
    try {
      if (normalized) {
        window.localStorage.setItem(WORKSPACE_STORAGE_KEY, normalized)
      } else {
        window.localStorage.removeItem(WORKSPACE_STORAGE_KEY)
      }
    } catch {
      // Ignore storage restrictions
    }
  }
  return normalized
}

export function shouldAttachWorkspaceHeader(path) {
  if (typeof path !== 'string') return false
  return path.startsWith('/api/') && !path.startsWith('/api/auth/')
}

export function resolveValidWorkspace(workspaces, preferredId) {
  if (!Array.isArray(workspaces) || workspaces.length === 0) return null
  if (preferredId) {
    const match = workspaces.find((ws) => ws && ws.id === preferredId)
    if (match) return match
  }
  return workspaces[0]
}

export function getCsrfTokenFromCookie() {
  if (typeof document === 'undefined' || !document.cookie) return ''
  const parts = document.cookie.split(';')
  for (const part of parts) {
    const trimmed = part.trim()
    if (trimmed.startsWith('meetflow_csrf=')) {
      return decodeURIComponent(trimmed.slice('meetflow_csrf='.length))
    }
  }
  return ''
}

export function getActiveCsrfToken() {
  return inMemoryCsrfToken || getCsrfTokenFromCookie()
}

function isAiEndpoint(path) {
  return /^\/api\/meetings\/[^/]+\/(?:analyze|compare|conflicts\/retry)$/.test(path)
}

export function getApiErrorMessage({ path, status, detail, code, fallbackError }) {
  const rawMessage = Array.isArray(detail)
    ? detail.map((issue) => issue.msg).join(' ')
    : typeof detail === 'string'
      ? detail
      : detail?.message
  const errorCode = code || detail?.code
  const isRateLimit = status === 429
    || errorCode === 'rate_limited'
    || (typeof rawMessage === 'string' && /rate.?limit|too many requests|\b429\b/i.test(rawMessage))

  if (isAiEndpoint(path) && isRateLimit) {
    return 'AI daily limit reached, try again later'
  }
  if (status === 403) {
    return rawMessage || 'Admin only: you do not have permission for this action.'
  }
  return rawMessage || `${fallbackError} (${status})`
}

export async function apiRequest(path, options = {}, config = {}) {
  const { skipAuthRedirect = false, fallbackError = 'Request failed' } = config
  const method = (options.method || 'GET').toUpperCase()
  const headers = new Headers(options.headers || {})

  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (shouldAttachWorkspaceHeader(path) && !headers.has('X-Workspace-Id')) {
    const workspaceId = getActiveWorkspaceId()
    if (workspaceId) {
      headers.set('X-Workspace-Id', workspaceId)
    }
  }
  if (STATE_CHANGING_METHODS.has(method)) {
    const csrf = getActiveCsrfToken()
    if (csrf) {
      headers.set('X-CSRF-Token', csrf)
    }
  }

  const response = await fetch(path, {
    credentials: 'include',
    ...options,
    method,
    headers,
  })

  if (response.status === 401 && !skipAuthRedirect) {
    inMemoryCsrfToken = ''
    if (unauthorizedHandler) {
      unauthorizedHandler()
    }
    if (typeof window !== 'undefined' && window.location.pathname !== '/login') {
      const next = `${window.location.pathname}${window.location.search}`
      window.location.assign(`/login?next=${encodeURIComponent(next)}`)
    }
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = body?.detail
    if (
      response.status === 404 &&
      typeof detail === 'string' &&
      detail.toLowerCase().includes('workspace not found') &&
      invalidWorkspaceHandler
    ) {
      invalidWorkspaceHandler()
    }
    const message = getApiErrorMessage({
      path,
      status: response.status,
      detail,
      code: body?.code,
      fallbackError,
    })
    const err = new Error(message)
    err.status = response.status
    throw err
  }

  if (response.status === 204) return null
  return response.json()
}
