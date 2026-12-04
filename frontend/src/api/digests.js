import { apiRequest } from './client.js'

function request(path, options) {
  return apiRequest(path, options, { fallbackError: 'Digest request failed' })
}

export function getWeeklyDigest(weekStart) {
  const query = weekStart ? `?week_start=${encodeURIComponent(weekStart)}` : ''
  return request(`/api/digests/weekly${query}`)
}

export function previewDigestSlack({ weekStart, personId, owner }) {
  return request('/api/digests/weekly/preview', {
    method: 'POST',
    body: JSON.stringify({
      week_start: weekStart,
      person_id: personId || null,
      owner,
    }),
  })
}

export function sendDigestSlack({ weekStart, personId, owner, confirm = true, retry = false }) {
  return request('/api/digests/weekly/send', {
    method: 'POST',
    body: JSON.stringify({
      week_start: weekStart,
      person_id: personId || null,
      owner,
      confirm,
      retry,
    }),
  })
}
