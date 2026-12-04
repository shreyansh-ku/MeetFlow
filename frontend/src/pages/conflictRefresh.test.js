import assert from 'node:assert/strict'
import test from 'node:test'

import {
  CONFLICT_RESOLUTION_OPTIONS,
  formatDisplayDate,
  groupRemindersByTask,
  parseCalendarDateInput,
  reminderTypeLabel,
  resolveAndRefreshConflict,
  sliceSectionItems,
} from './conflictRefresh.js'

test('a task refresh failure does not become a conflict error', async () => {
  const findings = { unresolved_count: 1, findings: [{ id: 'finding-1' }] }
  const result = await resolveAndRefreshConflict({
    resolve: async () => {},
    loadConflicts: async () => findings,
    loadTasks: async () => {
      throw new Error('Request failed (500)')
    },
  })

  assert.equal(result.conflictsLoaded, true)
  assert.equal(result.conflicts, findings)
  assert.equal(result.conflictError, '')
  assert.equal(result.tasksLoaded, false)
  assert.equal(result.tasksError, 'Request failed (500)')
})

test('a conflict refresh failure is reported separately from task success', async () => {
  const tasks = [{ id: 'task-1' }]
  const result = await resolveAndRefreshConflict({
    resolve: async () => {},
    loadConflicts: async () => {
      throw new Error('Conflict status unavailable')
    },
    loadTasks: async () => tasks,
  })

  assert.equal(result.conflictsLoaded, false)
  assert.equal(result.conflictError, 'Conflict status unavailable')
  assert.equal(result.tasksLoaded, true)
  assert.equal(result.tasks, tasks)
  assert.equal(result.tasksError, '')
})

test('conflict resolution buttons map to the expected backend choice values', () => {
  const mapped = Object.fromEntries(
    CONFLICT_RESOLUTION_OPTIONS.map((option) => [option.label, option.choice]),
  )
  assert.deepEqual(mapped, {
    'Keep earlier': 'keep_old',
    'Replace with new': 'replace',
    'Mark exception': 'mark_exception',
  })
})

test('day-first 02-12-2026 and ISO 2026-12-02 both normalize to 2026-12-02 and format as Dec 2', () => {
  assert.equal(parseCalendarDateInput('02-12-2026'), '2026-12-02')
  assert.equal(parseCalendarDateInput('02/12/2026'), '2026-12-02')
  assert.equal(parseCalendarDateInput('2026-12-02'), '2026-12-02')
  assert.equal(parseCalendarDateInput('31-02-2026'), null)
  assert.equal(parseCalendarDateInput(''), '')
  assert.equal(formatDisplayDate('2026-12-02'), 'Wed, Dec 2')
})

test('groupRemindersByTask collapses before_due and due_today into one card per task', () => {
  const items = [
    {
      id: 'r1',
      task_id: 't1',
      reminder_type: 'before_due',
      scheduled_at: '2026-11-27T03:30:00+00:00',
      description: 'Share sprint report',
    },
    {
      id: 'r2',
      task_id: 't1',
      reminder_type: 'due_today',
      scheduled_at: '2026-11-28T03:30:00+00:00',
      description: 'Share sprint report',
    },
  ]
  const upcoming = groupRemindersByTask(items)
  assert.equal(upcoming.length, 1)
  assert.equal(upcoming[0].id, 'r1')
  assert.equal(reminderTypeLabel(upcoming[0].reminder_type), 'Reminder: 1 day before')
  assert.deepEqual(upcoming[0].allIds, ['r1', 'r2'])

  const notifications = groupRemindersByTask(items, { preferLatest: true })
  assert.equal(notifications.length, 1)
  assert.equal(notifications[0].id, 'r2')
  assert.equal(reminderTypeLabel(notifications[0].reminder_type), 'Reminder: Due today')
})

test('sliceSectionItems caps digest sections at 5 items and reports +X more', () => {
  const seven = Array.from({ length: 7 }, (_, i) => ({ id: `item-${i}` }))
  const { visible, hiddenCount } = sliceSectionItems(seven, 5)
  assert.equal(visible.length, 5)
  assert.equal(hiddenCount, 2)
})

test('shouldCollapseText and paginateItems gate long blocks and Load more slices', async () => {
  const { paginateItems, shouldCollapseText } = await import('../components/textHelpers.js')

  assert.equal(shouldCollapseText('Short text', 4, 220), false)
  assert.equal(shouldCollapseText('a'.repeat(250), 4, 220), true)
  assert.equal(shouldCollapseText('l1\nl2\nl3\nl4\nl5', 4, 220), true)

  const page1 = paginateItems(Array.from({ length: 40 }, (_, i) => i), 15)
  assert.equal(page1.visible.length, 15)
  assert.equal(page1.remaining, 25)
  assert.equal(page1.total, 40)

  const pageAll = paginateItems([1, 2, 3], 15)
  assert.equal(pageAll.visible.length, 3)
  assert.equal(pageAll.remaining, 0)
})
