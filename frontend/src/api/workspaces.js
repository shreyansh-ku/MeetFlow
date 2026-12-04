import { apiRequest } from './client.js'

export function listWorkspaces() {
  return apiRequest('/api/workspaces', {}, { fallbackError: 'Could not load workspaces' })
}

export function createWorkspace(name) {
  return apiRequest(
    '/api/workspaces',
    {
      method: 'POST',
      body: JSON.stringify({ name }),
    },
    { fallbackError: 'Could not create workspace' },
  )
}

export function listWorkspaceMembers(workspaceId, includeRevoked = false) {
  const query = includeRevoked ? '?include_revoked=true' : ''
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members${query}`,
    {},
    { fallbackError: 'Could not load workspace members' },
  )
}

export function deactivateWorkspaceMember(workspaceId, userId) {
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(userId)}/deactivate`,
    { method: 'POST' },
    { fallbackError: 'Could not deactivate workspace member' },
  )
}

export function reactivateWorkspaceMember(workspaceId, userId) {
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(userId)}/reactivate`,
    { method: 'POST' },
    { fallbackError: 'Could not reactivate workspace member' },
  )
}

export function createWorkspaceInvite(workspaceId, email, role) {
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/invites`,
    {
      method: 'POST',
      body: JSON.stringify({ email, role }),
    },
    { fallbackError: 'Could not create workspace invite' },
  )
}

export function revokeWorkspaceInvite(workspaceId, inviteId) {
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/invites/${encodeURIComponent(inviteId)}`,
    { method: 'DELETE' },
    { fallbackError: 'Could not revoke workspace invite' },
  )
}

export function updateWorkspaceMemberRole(workspaceId, userId, role) {
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(userId)}`,
    {
      method: 'PATCH',
      body: JSON.stringify({ role }),
    },
    { fallbackError: 'Could not update member role' },
  )
}

export function removeWorkspaceMember(workspaceId, userId) {
  return apiRequest(
    `/api/workspaces/${encodeURIComponent(workspaceId)}/members/${encodeURIComponent(userId)}`,
    { method: 'DELETE' },
    { fallbackError: 'Could not remove workspace member' },
  )
}
