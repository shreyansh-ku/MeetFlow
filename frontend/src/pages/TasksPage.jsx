import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { TriangleAlert } from 'lucide-react'
import { listTasks, syncTaskToTrello, updateTaskStatus } from '../api/meetings.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { CollapsibleText } from '../components/CollapsibleText.jsx'
import { DEFAULT_LIST_STEP, paginateItems } from '../components/textHelpers.js'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'
import { getTrelloCardUrl } from './uxConsistency.js'

const taskStatuses = [
  ['pending', 'Pending'],
  ['in_progress', 'In progress'],
  ['completed', 'Completed'],
]
const statusFilters = [
  ['all', 'All'],
  ['pending', 'To do'],
  ['in_progress', 'In progress'],
  ['completed', 'Done'],
]

function formatDueDate(value) {
  return new Intl.DateTimeFormat('en', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(new Date(`${value}T00:00:00Z`))
}

function TasksPage() {
  const [tasks, setTasks] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [taskError, setTaskError] = useState('')
  const [statusAnnouncement, setStatusAnnouncement] = useState('')
  const [busyTaskId, setBusyTaskId] = useState('')
  const [syncingTaskId, setSyncingTaskId] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [statusFilter, setStatusFilter] = useState('all')
  const [ownerFilter, setOwnerFilter] = useState('')
  const [meetingFilter, setMeetingFilter] = useState('')
  const [sortBy, setSortBy] = useState('due')
  const [visibleCount, setVisibleCount] = useState(DEFAULT_LIST_STEP)

  const owners = [...new Set(tasks.map((task) => task.owner || '__unassigned__'))]
  const meetings = [...new Map(tasks.map((task) => [
    task.meeting_id,
    task.meeting_title,
  ]))]
  const filteredTasks = tasks.filter((task) => (
    (statusFilter === 'all' || task.task_status === statusFilter)
    && (!ownerFilter || (ownerFilter === '__unassigned__' ? !task.owner : task.owner === ownerFilter))
    && (!meetingFilter || task.meeting_id === meetingFilter)
  ))
  const sortedTasks = filteredTasks.slice().sort((first, second) => {
    if (sortBy === 'recent') return second.created_at.localeCompare(first.created_at)
    if (!first.due_date) return second.due_date ? 1 : 0
    if (!second.due_date) return -1
    return first.due_date.localeCompare(second.due_date)
  })
  const { visible: visibleTasks, remaining: remainingTasks } = paginateItems(sortedTasks, visibleCount)

  useEffect(() => {
    let active = true
    listTasks()
      .then((result) => {
        if (active) {
          setTasks(result)
          setError('')
        }
      })
      .catch((reason) => {
        if (active) setError(reason.message)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [refreshKey])

  async function handleStatusChange(taskId, nextStatus) {
    const previousTask = tasks.find((task) => task.id === taskId)
    if (!previousTask) return
    setBusyTaskId(taskId)
    setTaskError('')
    setStatusAnnouncement('')
    setTasks((current) => current.map((task) => (
      task.id === taskId ? { ...task, task_status: nextStatus } : task
    )))
    try {
      const updated = await updateTaskStatus(taskId, nextStatus)
      setTasks((current) => current.map((task) => task.id === taskId ? updated : task))
      const label = taskStatuses.find(([value]) => value === nextStatus)?.[1] || nextStatus
      setStatusAnnouncement(`${previousTask.description} status updated to ${label}.`)
    } catch (reason) {
      setTasks((current) => current.map((task) => (
        task.id === taskId ? previousTask : task
      )))
      setTaskError(reason.message)
    } finally {
      setBusyTaskId('')
    }
  }

  async function handleTrelloSync(taskId) {
    setSyncingTaskId(taskId)
    setTaskError('')
    setStatusAnnouncement('')
    try {
      const updated = await syncTaskToTrello(taskId)
      setTasks((current) => current.map((task) => (
        task.id === taskId ? updated : task
      )))
      setStatusAnnouncement(
        updated.external_sync_status === 'synced'
          ? 'Task synced to Trello.'
          : 'Trello sync status updated.',
      )
    } catch (reason) {
      setTaskError(reason.message)
      setRefreshKey((key) => key + 1)
    } finally {
      setSyncingTaskId('')
    }
  }

  function retryLoading() {
    setLoading(true)
    setError('')
    setRefreshKey((key) => key + 1)
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <Breadcrumb section="Workspace" page="Tasks" />
          <h1>
            Approved tasks
            {!loading && tasks.length > 0 && (
              <span className="header-count-muted">
                {' '}({remainingTasks > 0 ? `${visibleTasks.length} of ${sortedTasks.length}` : sortedTasks.length})
              </span>
            )}
          </h1>
          <p className="page-description">
            Only tasks you explicitly approved appear here. Update their execution status as work progresses.
          </p>
        </div>
      </header>

      {error && (
        <div className="notice notice-error" role="alert">
          <p>Tasks could not be loaded: {error}</p>
          <button className="button button-secondary" onClick={retryLoading} type="button">
            Try again
          </button>
        </div>
      )}
      {taskError && <p className="field-error" role="alert">{taskError}</p>}
      <p className="sr-only" role="status" aria-live="polite">{statusAnnouncement}</p>

      {loading ? (
        <LoadingSkeleton label="Loading approved tasks…" rows={3} />
      ) : tasks.length === 0 && !error ? (
        <div className="empty-state">
          <h2>No approved tasks</h2>
          <p>Review proposed actions from a meeting and approve the tasks you want to track.</p>
          <Link className="button button-secondary" to="/meetings">View meetings</Link>
        </div>
      ) : tasks.length > 0 ? (
        <>
          <div className="task-filters" role="group" aria-label="Task filters">
            <div className="task-filter-status" role="group" aria-label="Filter by status">
              {statusFilters.map(([value, label]) => (
                <button
                  className={statusFilter === value ? 'filter-chip active' : 'filter-chip'}
                  type="button"
                  key={value}
                  aria-pressed={statusFilter === value}
                  onClick={() => setStatusFilter(value)}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="task-filter-select">
              Owner
              <select value={ownerFilter} onChange={(event) => setOwnerFilter(event.target.value)}>
                <option value="">All owners</option>
                {owners.map((owner) => (
                  <option value={owner} key={owner}>
                    {owner === '__unassigned__' ? 'Unassigned' : owner}
                  </option>
                ))}
              </select>
            </label>
            <label className="task-filter-select">
              Meeting
              <select value={meetingFilter} onChange={(event) => setMeetingFilter(event.target.value)}>
                <option value="">All meetings</option>
                {meetings.map(([id, title]) => (
                  <option value={id} key={id}>{title}</option>
                ))}
              </select>
            </label>
            <label className="task-filter-select">
              Sort by
              <select value={sortBy} onChange={(event) => setSortBy(event.target.value)}>
                <option value="due">Due date (earliest)</option>
                <option value="recent">Recently added</option>
              </select>
            </label>
          </div>
          {filteredTasks.length === 0 ? (
            <div className="empty-state">
              <h2>No tasks match these filters</h2>
              <p>Adjust the status, owner, or meeting filters to see more tasks.</p>
              <button
                className="button button-secondary"
                type="button"
                onClick={() => {
                  setStatusFilter('all')
                  setOwnerFilter('')
                  setMeetingFilter('')
                }}
              >
                Clear filters
              </button>
            </div>
          ) : (
            <div className="table-wrap">
              <table className="task-list-table responsive-table">
                <thead>
                  <tr>
                    <th scope="col">Task</th>
                    <th scope="col">Speaker</th>
                    <th scope="col">Owner</th>
                    <th scope="col">Due</th>
                    <th scope="col">Status</th>
                    <th scope="col">Trello</th>
                    <th scope="col">Source meeting</th>
                    <th scope="col">Evidence</th>
                  </tr>
                </thead>
                <tbody className="stagger-list">
                  {visibleTasks.map((task) => {
                    const overdue = Boolean(
                      task.due_date
                      && task.task_status !== 'completed'
                      && task.due_date < new Date().toISOString().slice(0, 10),
                    )
                    const trelloCardUrl = getTrelloCardUrl(task)
                    return (
                      <tr key={task.id}>
                        <td data-label="Task">
                          <CollapsibleText
                            text={task.description}
                            lines={3}
                            minChars={160}
                            className="task-table-description"
                          />
                        </td>
                        <td data-label="Speaker">
                          {task.speaker_name
                            ? <span title={task.speaker_name}>{task.speaker_name}</span>
                            : <span className="muted">{task.speaker_attribution_status === 'ambiguous' ? 'Unclear' : 'Not identified'}</span>}
                        </td>
                        <td data-label="Owner">{task.owner ? <span title={task.owner}>{task.owner}</span> : <span className="muted">Unassigned</span>}</td>
                        <td data-label="Due">
                          {task.due_date ? (
                            <time
                              className={overdue ? 'due-date overdue' : 'due-date'}
                              dateTime={task.due_date}
                              title={task.due_date}
                            >
                              {overdue && <TriangleAlert size={14} aria-hidden="true" />}
                              {overdue ? 'Overdue · ' : ''}{formatDueDate(task.due_date)}
                              {task.deadline_certainty === 'resolved' && (
                                <span className="metadata-chip resolved-date">Resolved from phrase</span>
                              )}
                            </time>
                          ) : task.deadline_text || task.due_date_text ? (
                            <span>
                              {task.deadline_text || task.due_date_text}
                              <span className={task.deadline_certainty === 'ambiguous' ? 'date-unresolved ambiguous-date' : 'date-unresolved'}>
                                {task.deadline_certainty === 'ambiguous' ? 'Ambiguous — confirmation required' : 'Date not resolved'}
                              </span>
                            </span>
                          ) : <span className="muted">No date</span>}
                        </td>
                        <td data-label="Status">
                          <label className="task-status-control">
                            <span className="sr-only">Status for {task.description}</span>
                            <select
                              value={task.task_status}
                              onChange={(event) => handleStatusChange(task.id, event.target.value)}
                              disabled={busyTaskId === task.id}
                            >
                              {taskStatuses.map(([value, label]) => (
                                <option key={value} value={value}>{label}</option>
                              ))}
                            </select>
                          </label>
                        </td>
                        <td data-label="Trello">
                          {task.external_sync_status === 'synced' ? (
                            <span className="trello-sync-status">
                              <span className="status-chip">Synced</span>
                              {trelloCardUrl && (
                                <a href={trelloCardUrl} target="_blank" rel="noopener noreferrer">
                                  Open in Trello
                                </a>
                              )}
                            </span>
                          ) : (
                            <button
                              className="button button-secondary"
                              type="button"
                              onClick={() => handleTrelloSync(task.id)}
                              disabled={syncingTaskId === task.id}
                              title={task.external_sync_error || 'Create a Trello card'}
                            >
                              {syncingTaskId === task.id
                                ? 'Syncing…'
                                : task.external_sync_status === 'failed'
                                  ? 'Retry sync'
                                  : 'Sync to Trello'}
                            </button>
                          )}
                        </td>
                        <td data-label="Source meeting">
                          <Link className="clamp-2-lines" title={task.meeting_title} to={`/meetings/${task.meeting_id}`}>
                            {task.meeting_title}
                          </Link>
                        </td>
                        <td data-label="Evidence">
                          <details className="task-evidence-details">
                            <summary>View quote</summary>
                            <blockquote className="evidence-quote">
                              <CollapsibleText text={task.evidence_text} lines={3} minChars={180} />
                              <footer>Source: meeting transcript</footer>
                            </blockquote>
                          </details>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
              {remainingTasks > 0 && (
                <div className="load-more-row">
                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={() => setVisibleCount((current) => current + DEFAULT_LIST_STEP)}
                  >
                    Load more ({remainingTasks} remaining)
                  </button>
                </div>
              )}
            </div>
          )}
        </>
      ) : null}
    </section>
  )
}

export default TasksPage
