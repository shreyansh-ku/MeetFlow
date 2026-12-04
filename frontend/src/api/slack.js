import { apiRequest } from './client.js'

function request(path, options) {
  return apiRequest(path, options, { fallbackError: 'Slack request failed' })
}

export function getSlackSettings() {
  return request('/api/settings/slack')
}

export function testSlackSettings() {
  return request('/api/settings/slack/test', { method: 'POST' })
}
