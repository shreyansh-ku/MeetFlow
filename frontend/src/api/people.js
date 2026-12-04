import { apiRequest } from './client.js'

function request(path, options) {
  return apiRequest(path, options, { fallbackError: 'People request failed' })
}

export function listPeople(activeOnly = false) {
  return request(`/api/people${activeOnly ? '?active_only=true' : ''}`)
}

export function getPerson(id) {
  return request(`/api/people/${id}`)
}

export function createPerson(payload) {
  return request('/api/people', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updatePerson(id, payload) {
  return request(`/api/people/${id}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function deactivatePerson(id) {
  return request(`/api/people/${encodeURIComponent(id)}/deactivate`, {
    method: 'POST',
  })
}

export function reactivatePerson(id) {
  return request(`/api/people/${encodeURIComponent(id)}/reactivate`, {
    method: 'POST',
  })
}

export function getPersonSuggestions() {
  return request('/api/people/suggestions')
}
