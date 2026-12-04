import { apiRequest } from './client.js'

function request(path, options) {
  return apiRequest(path, options, { fallbackError: 'Trello request failed' })
}

export function discoverTrello() {
  return request('/api/trello/discovery')
}

export function saveTrelloDestination(destination) {
  return request('/api/trello/config', {
    method: 'PUT',
    body: JSON.stringify(destination),
  })
}
