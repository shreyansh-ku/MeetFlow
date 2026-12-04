import { apiRequest } from './client.js'

export function getAuthConfig() {
  return apiRequest('/api/auth/config', {}, { skipAuthRedirect: true, fallbackError: 'Failed to load auth config' })
}

export function getCurrentUser() {
  return apiRequest(
    '/api/auth/me',
    { cache: 'no-store' },
    { skipAuthRedirect: true, fallbackError: 'Failed to check session' },
  )
}

export function loginWithPassword(email, password) {
  return apiRequest(
    '/api/auth/login',
    {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    },
    { skipAuthRedirect: true, fallbackError: 'Sign in failed' },
  )
}

export function logoutSession() {
  return apiRequest('/api/auth/logout', { method: 'POST' }, { skipAuthRedirect: true, fallbackError: 'Logout failed' })
}

export function changePassword(currentPassword, newPassword) {
  return apiRequest(
    '/api/auth/change-password',
    {
      method: 'POST',
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    },
    { fallbackError: 'Password change failed' },
  )
}

export function listUsers() {
  return apiRequest('/api/users', {}, { fallbackError: 'Failed to load users' })
}

export function createUser(payload) {
  return apiRequest(
    '/api/users',
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
    { fallbackError: 'Failed to create user' },
  )
}

export function deactivateUser(userId) {
  return apiRequest(
    `/api/users/${encodeURIComponent(userId)}/deactivate`,
    { method: 'POST' },
    { fallbackError: 'Failed to deactivate user' },
  )
}

export function reactivateUser(userId) {
  return apiRequest(
    `/api/users/${encodeURIComponent(userId)}/reactivate`,
    { method: 'POST' },
    { fallbackError: 'Failed to reactivate user' },
  )
}
