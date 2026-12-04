import { apiRequest } from './client.js'

function request(path) {
  return apiRequest(path, {}, { fallbackError: 'Decision request failed' })
}

export function getDecisionLog(filters) {
  const params = new URLSearchParams()
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== '' && value !== null && value !== undefined) {
      params.set(key, value)
    }
  })
  return request(`/api/decisions?${params.toString()}`)
}

export function getDecisionHistory(decisionId) {
  return request(`/api/decisions/${encodeURIComponent(decisionId)}/history`)
}
