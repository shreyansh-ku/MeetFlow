export const CONFLICT_RESOLUTION_OPTIONS = [
  { choice: 'keep_old', label: 'Keep earlier' },
  { choice: 'replace', label: 'Replace with new' },
  { choice: 'mark_exception', label: 'Mark exception' },
]

export function normalizeDecisionKey(text) {
  return String(text || '').trim().toLowerCase().replace(/\s+/g, ' ')
}

function isValidCalendarDate(year, month, day) {
  if (month < 1 || month > 12 || day < 1 || day > 31) return false
  const check = new Date(Date.UTC(year, month - 1, day))
  return (
    check.getUTCFullYear() === year
    && check.getUTCMonth() === month - 1
    && check.getUTCDate() === day
  )
}

export function parseCalendarDateInput(raw) {
  const value = String(raw || '').trim()
  if (!value) return ''

  const isoMatch = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(value)
  if (isoMatch) {
    const year = Number(isoMatch[1])
    const month = Number(isoMatch[2])
    const day = Number(isoMatch[3])
    if (!isValidCalendarDate(year, month, day)) return null
    return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
  }

  // Day-first convention: dd-mm-yyyy, dd/mm/yyyy, dd.mm.yyyy
  const dmyMatch = /^(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})$/.exec(value)
  if (dmyMatch) {
    const day = Number(dmyMatch[1])
    const month = Number(dmyMatch[2])
    const year = Number(dmyMatch[3])
    if (!isValidCalendarDate(year, month, day)) return null
    return `${String(year).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(day).padStart(2, '0')}`
  }

  return null
}

export function formatDisplayDate(isoDate) {
  if (!isoDate) return ''
  return new Intl.DateTimeFormat('en', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(new Date(`${isoDate}T00:00:00Z`))
}

export function reminderTypeLabel(reminderType) {
  if (reminderType === 'due_today') return 'Reminder: Due today'
  if (reminderType === 'before_due') return 'Reminder: 1 day before'
  return ''
}

export function sliceSectionItems(items, limit = 5) {
  const list = items || []
  return {
    visible: list.slice(0, limit),
    hiddenCount: Math.max(0, list.length - limit),
  }
}

export function groupRemindersByTask(items, { preferLatest = false } = {}) {
  const byTask = new Map()
  for (const item of items || []) {
    const key = item.task_id || item.id
    const existing = byTask.get(key)
    if (!existing) {
      byTask.set(key, { ...item, allIds: [item.id] })
      continue
    }
    existing.allIds.push(item.id)
    const shouldReplace = preferLatest
      ? item.reminder_type === 'due_today' && existing.reminder_type !== 'due_today'
      : item.scheduled_at < existing.scheduled_at
    if (shouldReplace) {
      byTask.set(key, { ...item, allIds: existing.allIds })
    }
  }
  return Array.from(byTask.values())
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error)
}

export async function resolveAndRefreshConflict({
  resolve,
  loadConflicts,
  loadTasks,
}) {
  await resolve()
  const [conflictsResult, tasksResult] = await Promise.allSettled([
    loadConflicts(),
    loadTasks(),
  ])
  return {
    conflictsLoaded: conflictsResult.status === 'fulfilled',
    conflicts: conflictsResult.status === 'fulfilled' ? conflictsResult.value : null,
    conflictError: conflictsResult.status === 'rejected'
      ? errorMessage(conflictsResult.reason)
      : '',
    tasksLoaded: tasksResult.status === 'fulfilled',
    tasks: tasksResult.status === 'fulfilled' ? tasksResult.value : null,
    tasksError: tasksResult.status === 'rejected'
      ? errorMessage(tasksResult.reason)
      : '',
  }
}
