import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { dismissReminders, listReminders, retryReminderSlack } from '../api/reminders.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { CollapsibleText } from '../components/CollapsibleText.jsx'
import { DEFAULT_LIST_STEP, paginateItems } from '../components/textHelpers.js'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'
import { groupRemindersByTask, reminderTypeLabel } from './conflictRefresh.js'

function formatDate(value) {
  if (!value) return 'No date'
  return new Intl.DateTimeFormat('en', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(new Date(`${value}T00:00:00Z`))
}

function DeliveryStatus({ item, onRetry, retryingId }) {
  if (!item.delivery_status) return null
  const labelMap = {
    sent: `Slack: sent (${item.delivery_channel === 'slack_dm' ? 'DM' : 'webhook'})`,
    failed: `Slack: failed${item.delivery_error ? ` — ${item.delivery_error}` : ''}`,
    skipped: `Slack: skipped${item.delivery_error ? ` (${item.delivery_error})` : ''}`,
    pending: 'Slack: pending',
    sending: 'Slack: sending…',
  }
  return (
    <p className="muted" role="status">
      {labelMap[item.delivery_status] || `Slack: ${item.delivery_status}`}
      {item.delivery_status === 'failed' && onRetry && (
        <>
          {' '}
          <button
            className="button button-secondary"
            type="button"
            onClick={() => onRetry(item.id)}
            disabled={retryingId === item.id}
          >
            {retryingId === item.id ? 'Retrying…' : 'Retry Slack'}
          </button>
        </>
      )}
    </p>
  )
}

function ReminderList({ title, items, onDismiss, onRetry, retryingId }) {
  const [visibleCount, setVisibleCount] = useState(DEFAULT_LIST_STEP)
  const { visible: visibleItems, remaining } = paginateItems(items, visibleCount)

  return (
    <section className="reminder-section" aria-labelledby={`${title}-heading`}>
      <h2 id={`${title}-heading`}>
        {title}
        {items.length > 0 && (
          <span className="header-count-muted">
            {' '}({remaining > 0 ? `${visibleItems.length} of ${items.length}` : items.length})
          </span>
        )}
      </h2>
      {items.length === 0 ? (
        <p className="muted">No reminders here.</p>
      ) : (
        <>
          <div className="reminder-list">
            {visibleItems.map((item) => {
              const typeLabel = reminderTypeLabel(item.reminder_type)
              return (
                <article className="reminder-card" key={item.task_id || item.id}>
                  <div className="reminder-card-body">
                    <CollapsibleText
                      text={item.description}
                      lines={3}
                      minChars={160}
                      className="reminder-title"
                    />
                    <p className="muted">
                      {item.owner ? `Owner: ${item.owner} · ` : ''}
                      Due {formatDate(item.due_date)}
                      {typeLabel ? ` · ${typeLabel}` : ''}
                    </p>
                    <Link
                      className="reminder-source clamp-2-lines"
                      title={item.meeting_title}
                      to={`/meetings/${item.meeting_id}`}
                    >
                      {item.meeting_title}
                    </Link>
                    <DeliveryStatus item={item} onRetry={onRetry} retryingId={retryingId} />
                  </div>
                  {onDismiss && (
                    <button
                      className="button button-secondary"
                      type="button"
                      onClick={() => onDismiss(item.allIds || [item.id])}
                    >
                      Dismiss
                    </button>
                  )}
                </article>
              )
            })}
          </div>
          {remaining > 0 && (
            <div className="load-more-row">
              <button
                type="button"
                className="button button-secondary button-sm"
                onClick={() => setVisibleCount((current) => current + DEFAULT_LIST_STEP)}
              >
                Load more ({remaining} remaining)
              </button>
            </div>
          )}
        </>
      )}
    </section>
  )
}

function RemindersPage() {
  const [data, setData] = useState({ timezone: 'UTC', notifications: [], upcoming: [], overdue: [] })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [retryingId, setRetryingId] = useState('')

  useEffect(() => {
    let active = true
    listReminders()
      .then((result) => {
        if (active) {
          setData(result)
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

  useEffect(() => {
    const interval = window.setInterval(() => setRefreshKey((key) => key + 1), 60000)
    return () => window.clearInterval(interval)
  }, [])

  async function handleDismiss(reminderIds) {
    try {
      await dismissReminders(reminderIds)
      setRefreshKey((key) => key + 1)
    } catch (reason) {
      setError(reason.message)
    }
  }

  async function handleRetrySlack(reminderId) {
    setRetryingId(reminderId)
    setError('')
    try {
      await retryReminderSlack(reminderId)
      setRefreshKey((key) => key + 1)
    } catch (reason) {
      setError(reason.message)
    } finally {
      setRetryingId('')
    }
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <Breadcrumb section="Workspace" page="Reminders" />
          <h1>Deadline reminders</h1>
          <p className="page-description">
            In-app reminders for approved, incomplete tasks. Workspace timezone: {data.timezone}.
          </p>
        </div>
        <button className="button button-secondary" type="button" onClick={() => setRefreshKey((key) => key + 1)}>
          Refresh
        </button>
      </header>
      {error && <div className="notice notice-error" role="alert"><p>{error}</p></div>}
      {loading ? (
        <LoadingSkeleton label="Loading reminders…" rows={3} />
      ) : (
        <div className="reminder-grid stagger-list">
          <ReminderList
            title="Notifications"
            items={groupRemindersByTask(data.notifications, { preferLatest: true })}
            onDismiss={handleDismiss}
            onRetry={handleRetrySlack}
            retryingId={retryingId}
          />
          <ReminderList
            title="Upcoming"
            items={groupRemindersByTask(data.upcoming)}
            onRetry={handleRetrySlack}
            retryingId={retryingId}
          />
          <ReminderList
            title="Overdue"
            items={groupRemindersByTask(data.overdue)}
            onRetry={handleRetrySlack}
            retryingId={retryingId}
          />
        </div>
      )}
    </section>
  )
}

export default RemindersPage
