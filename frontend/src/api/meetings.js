import { apiRequest } from './client.js'

function request(path, options) {
  return apiRequest(path, options, { fallbackError: 'Request failed' })
}

export function listMeetings() {
  return request('/api/meetings')
}

export function getMeeting(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}`)
}

export function createMeeting(meeting) {
  return request('/api/meetings', {
    method: 'POST',
    body: JSON.stringify(meeting),
  })
}

export function updateMeetingProject(meetingId, projectId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}`, {
    method: 'PATCH',
    body: JSON.stringify({ project_id: projectId }),
  })
}

export function analyzeMeeting(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}/analyze`, {
    method: 'POST',
  })
}

export function getMeetingComparisons(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}/comparisons`)
}

export function getMeetingConflicts(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}/conflicts`)
}

export function retryConflictDetection(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}/conflicts/retry`, {
    method: 'POST',
  })
}

export function resolveConflict(findingId, choice, change = false) {
  return request(`/api/conflicts/${encodeURIComponent(findingId)}/resolve`, {
    method: 'POST',
    body: JSON.stringify({ choice, change }),
  })
}

export function compareMeeting(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}/compare`, {
    method: 'POST',
  })
}

export function getMeetingTasks(meetingId) {
  return request(`/api/meetings/${encodeURIComponent(meetingId)}/tasks`)
}

export function updateProposedTask(meetingId, taskId, updates) {
  return request(
    `/api/meetings/${encodeURIComponent(meetingId)}/tasks/${encodeURIComponent(taskId)}`,
    { method: 'PATCH', body: JSON.stringify(updates) },
  )
}

export function approveTask(meetingId, taskId) {
  return request(
    `/api/meetings/${encodeURIComponent(meetingId)}/tasks/${encodeURIComponent(taskId)}/approve`,
    { method: 'POST' },
  )
}

export function rejectTask(meetingId, taskId) {
  return request(
    `/api/meetings/${encodeURIComponent(meetingId)}/tasks/${encodeURIComponent(taskId)}/reject`,
    { method: 'POST' },
  )
}

export function removeProposedTask(meetingId, taskId) {
  return request(
    `/api/meetings/${encodeURIComponent(meetingId)}/tasks/${encodeURIComponent(taskId)}`,
    { method: 'DELETE' },
  )
}

export function undoTaskReview(meetingId, taskId) {
  return request(
    `/api/meetings/${encodeURIComponent(meetingId)}/tasks/${encodeURIComponent(taskId)}/undo`,
    { method: 'POST' },
  )
}

export function listTasks() {
  return request('/api/tasks')
}

export function updateTaskStatus(taskId, taskStatus) {
  return request(`/api/tasks/${encodeURIComponent(taskId)}`, {
    method: 'PATCH',
    body: JSON.stringify({ task_status: taskStatus }),
  })
}

export function syncTaskToTrello(taskId) {
  return request(`/api/tasks/${encodeURIComponent(taskId)}/sync-trello`, {
    method: 'POST',
  })
}

export function saveComparisonDecision(meetingId, comparisonId, decision) {
  return request(
    `/api/meetings/${encodeURIComponent(meetingId)}/comparisons/${encodeURIComponent(comparisonId)}/decision`,
    { method: 'POST', body: JSON.stringify({ decision }) },
  )
}
