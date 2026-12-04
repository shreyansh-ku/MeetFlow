import { apiRequest } from './client.js'

function request(path, options) {
  return apiRequest(path, options, { fallbackError: 'Reminder request failed' })
}

export function listReminders() {
  return request('/api/reminders')
}

export function dismissReminders(reminderIds) {
  return request('/api/reminders/dismiss', {
    method: 'POST',
    body: JSON.stringify({ reminder_ids: reminderIds }),
  })
}

export function retryReminderSlack(reminderId) {
  return request(`/api/reminders/${encodeURIComponent(reminderId)}/retry-slack`, {
    method: 'POST',
  })
}
