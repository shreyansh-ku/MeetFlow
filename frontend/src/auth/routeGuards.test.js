import assert from 'node:assert/strict'
import test from 'node:test'

import {
  apiRequest,
  getActiveWorkspaceId,
  resolveValidWorkspace,
  setActiveWorkspaceId,
  setInvalidWorkspaceHandler,
  shouldAttachWorkspaceHeader,
} from '../api/client.js'
import {
  buildLoginRedirect,
  canAccessNavItem,
  canAccessWorkspaceNavItem,
  getLandingActions,
  getLoginErrorMessage,
  getLoginRedirectTarget,
  getRouteAccess,
  getWorkspaceRouteAccess,
  isPublicRoute,
  isWorkspaceAdminRole,
  sanitizeNextPath,
  shouldClearAuthOnStatus,
} from './routeGuards.js'

test('sanitizeNextPath accepts safe relative paths and rejects open redirects', () => {
  assert.equal(sanitizeNextPath('/meetings'), '/meetings')
  assert.equal(sanitizeNextPath('/tasks?status=pending'), '/tasks?status=pending')
  assert.equal(sanitizeNextPath(''), '/meetings')
  assert.equal(sanitizeNextPath(null), '/meetings')
  assert.equal(sanitizeNextPath('/login?next=/tasks'), '/meetings')
  assert.equal(sanitizeNextPath('//evil.com'), '/meetings')
  assert.equal(sanitizeNextPath('/\\evil.com'), '/meetings')
  assert.equal(sanitizeNextPath('https://evil.com'), '/meetings')
  assert.equal(sanitizeNextPath('/%2f/evil.com'), '/meetings')
  assert.equal(sanitizeNextPath('javascript:alert(1)'), '/meetings')
})

test('buildLoginRedirect preserves target path and search without looping on /login', () => {
  assert.equal(buildLoginRedirect('/meetings/123', '?tab=review'), '/login?next=%2Fmeetings%2F123%3Ftab%3Dreview')
  assert.equal(buildLoginRedirect('/settings/users', ''), '/login?next=%2Fsettings%2Fusers')
  assert.equal(buildLoginRedirect('/login', '?next=/tasks'), '/login')
})

test('getRouteAccess: loading renders loading state without redirecting', () => {
  assert.equal(getRouteAccess({ loading: true, user: null, requireAdmin: false }), 'loading')
  assert.equal(getRouteAccess({ loading: true, user: null, requireAdmin: true }), 'loading')
})

test('getRouteAccess: 401 / unauthenticated redirects to login with next, non-401 keeps error state', () => {
  assert.equal(shouldClearAuthOnStatus(401), true)
  assert.equal(shouldClearAuthOnStatus(403), false)
  assert.equal(shouldClearAuthOnStatus(500), false)
  assert.equal(getRouteAccess({ loading: false, user: null, error: '', requireAdmin: false }), 'redirect_login')
  assert.equal(getRouteAccess({ loading: false, user: null, error: 'Server error', requireAdmin: false }), 'session_error')
})

test('getRouteAccess: authenticated member on admin route gets forbidden_admin (Admin only); admin renders', () => {
  assert.equal(
    getRouteAccess({ loading: false, user: { id: 'u1', role: 'member' }, requireAdmin: false }),
    'allow',
  )
  assert.equal(
    getRouteAccess({ loading: false, user: { id: 'u1', role: 'member' }, requireAdmin: true }),
    'forbidden_admin',
  )
  assert.equal(
    getRouteAccess({ loading: false, user: { id: 'u2', role: 'admin' }, requireAdmin: true }),
    'allow',
  )
})

test('canAccessNavItem hides admin-only links for members and shows them for admins', () => {
  assert.equal(canAccessNavItem(null, false), false)
  assert.equal(canAccessNavItem({ role: 'member' }, false), true)
  assert.equal(canAccessNavItem({ role: 'member' }, true), false)
  assert.equal(canAccessNavItem({ role: 'admin' }, true), true)
})

test('getLoginErrorMessage maps every OAuth failure code to a clear message', () => {
  for (const code of [
    'state_cookie_missing',
    'state_mismatch',
    'token_exchange_failed',
    'id_token_invalid',
    'email_unverified',
    'not_invited',
    'oauth_failed',
  ]) {
    const msg = getLoginErrorMessage(code)
    assert.ok(msg.length > 10, `Missing message for ${code}`)
  }
  assert.equal(getLoginErrorMessage(''), '')
  assert.match(getLoginErrorMessage('not_invited'), /Not invited/)
})

test('isPublicRoute separates / and /login from protected workspace routes', () => {
  assert.equal(isPublicRoute('/'), true)
  assert.equal(isPublicRoute('/login'), true)
  assert.equal(isPublicRoute('/meetings'), false)
  assert.equal(isPublicRoute('/meetings/new'), false)
  assert.equal(isPublicRoute('/settings/users'), false)
})

test('getLandingActions links anonymous users to /login?next=... and authenticated users to /meetings', () => {
  assert.deepEqual(getLandingActions(null), [
    { label: 'Create meeting', to: '/login?next=%2Fmeetings%2Fnew', variant: 'primary' },
    { label: 'Open workspace', to: '/login?next=%2Fmeetings', variant: 'secondary' },
  ])
  assert.deepEqual(getLandingActions({ id: 'u1', role: 'member' }), [
    { label: 'Open workspace', to: '/meetings', variant: 'primary' },
  ])
})

test('getLoginRedirectTarget redirects authenticated /login visitors to next or /meetings', () => {
  assert.equal(getLoginRedirectTarget(null, '/tasks'), null)
  assert.equal(getLoginRedirectTarget({ id: 'u1' }, '/meetings/new'), '/meetings/new')
  assert.equal(getLoginRedirectTarget({ id: 'u1' }, ''), '/meetings')
  assert.equal(getLoginRedirectTarget({ id: 'u1' }, '//evil.com'), '/meetings')
})

test('shouldAttachWorkspaceHeader sends X-Workspace-Id on non-auth /api calls only', async () => {
  assert.equal(shouldAttachWorkspaceHeader('/api/meetings'), true)
  assert.equal(shouldAttachWorkspaceHeader('/api/workspaces/123/members'), true)
  assert.equal(shouldAttachWorkspaceHeader('/api/auth/me'), false)
  assert.equal(shouldAttachWorkspaceHeader('/api/auth/login'), false)
  assert.equal(shouldAttachWorkspaceHeader('/health'), false)

  setActiveWorkspaceId('ws-alpha')
  assert.equal(getActiveWorkspaceId(), 'ws-alpha')

  const recorded = []
  const originalFetch = globalThis.fetch
  globalThis.fetch = async (url, init) => {
    recorded.push({ url, workspaceHeader: init.headers.get('X-Workspace-Id') })
    return {
      ok: true,
      status: 200,
      json: async () => ({ ok: true }),
    }
  }
  try {
    await apiRequest('/api/meetings')
    await apiRequest('/api/auth/me')
    assert.deepEqual(recorded, [
      { url: '/api/meetings', workspaceHeader: 'ws-alpha' },
      { url: '/api/auth/me', workspaceHeader: null },
    ])
  } finally {
    globalThis.fetch = originalFetch
    setActiveWorkspaceId('')
  }
})

test('resolveValidWorkspace falls back to first workspace when stored id is invalid or 404 fires', async () => {
  const list = [
    { id: 'ws-1', name: 'Personal', role: 'owner' },
    { id: 'ws-2', name: 'Team', role: 'member' },
  ]
  assert.equal(resolveValidWorkspace(list, 'ws-2').id, 'ws-2')
  assert.equal(resolveValidWorkspace(list, 'ws-deleted').id, 'ws-1')
  assert.equal(resolveValidWorkspace(list, '').id, 'ws-1')
  assert.equal(resolveValidWorkspace([], 'ws-1'), null)

  let fallbackTriggered = false
  setInvalidWorkspaceHandler(() => {
    fallbackTriggered = true
  })
  setActiveWorkspaceId('ws-missing')
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => ({
    ok: false,
    status: 404,
    json: async () => ({ detail: 'Workspace not found.' }),
  })
  try {
    await assert.rejects(() => apiRequest('/api/meetings'), /Workspace not found/)
    assert.equal(fallbackTriggered, true)
  } finally {
    globalThis.fetch = originalFetch
    setInvalidWorkspaceHandler(null)
    setActiveWorkspaceId('')
  }
})

test('workspace role gating controls Members, People write, Trello, Slack, while Users stays global admin', () => {
  const memberUser = { id: 'u1', role: 'member' }
  const globalAdmin = { id: 'u2', role: 'admin' }
  const wsOwner = { id: 'w1', role: 'owner' }
  const wsAdmin = { id: 'w2', role: 'admin' }
  const wsMember = { id: 'w3', role: 'member' }

  assert.equal(isWorkspaceAdminRole(wsOwner), true)
  assert.equal(isWorkspaceAdminRole(wsAdmin), true)
  assert.equal(isWorkspaceAdminRole(wsMember), false)

  assert.equal(canAccessWorkspaceNavItem(memberUser, wsOwner, 'workspace_admin'), true)
  assert.equal(canAccessWorkspaceNavItem(memberUser, wsAdmin, 'workspace_admin'), true)
  assert.equal(canAccessWorkspaceNavItem(globalAdmin, wsMember, 'workspace_admin'), false)
  assert.equal(canAccessWorkspaceNavItem(memberUser, wsOwner, 'global_admin'), false)
  assert.equal(canAccessWorkspaceNavItem(globalAdmin, wsMember, 'global_admin'), true)

  assert.equal(
    getWorkspaceRouteAccess({
      user: globalAdmin,
      activeWorkspace: wsMember,
      requireWorkspaceAdmin: true,
    }),
    'forbidden_admin',
  )
  assert.equal(
    getWorkspaceRouteAccess({
      user: memberUser,
      activeWorkspace: wsAdmin,
      requireWorkspaceAdmin: true,
    }),
    'allow',
  )
  assert.equal(
    getWorkspaceRouteAccess({
      user: memberUser,
      activeWorkspace: wsOwner,
      requireGlobalAdmin: true,
    }),
    'forbidden_admin',
  )
})
