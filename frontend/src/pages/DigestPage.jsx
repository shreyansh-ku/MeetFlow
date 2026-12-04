import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { getWeeklyDigest, previewDigestSlack, sendDigestSlack } from '../api/digests.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { CollapsibleText } from '../components/CollapsibleText.jsx'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'
import { sliceSectionItems } from './conflictRefresh.js'

function toMonday(value) {
  const date = new Date(`${value}T12:00:00Z`)
  const mondayOffset = (date.getUTCDay() + 6) % 7
  date.setUTCDate(date.getUTCDate() - mondayOffset)
  return date.toISOString().slice(0, 10)
}

function todayIso() {
  return new Date().toISOString().slice(0, 10)
}

function formatDate(value) {
  if (!value) return 'No date'
  return new Intl.DateTimeFormat('en', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  }).format(new Date(`${value}T00:00:00Z`))
}

const MAX_SECTION_ITEMS = 5

function ItemList({ title, items, descriptionKey = 'description' }) {
  const { visible: visibleItems, hiddenCount } = sliceSectionItems(items, MAX_SECTION_ITEMS)
  return (
    <section className="digest-section">
      <h3>{title}</h3>
      {items.length === 0 ? (
        <p className="muted">None</p>
      ) : (
        <>
          <ul className="digest-list">
            {visibleItems.map((item, index) => {
              const text = item[descriptionKey] || item.decision || item.explanation || ''
              return (
                <li key={item.id || `${title}-${index}`}>
                  <Link to={`/meetings/${item.meeting_id}`}>
                    <CollapsibleText text={text} lines={3} minChars={180} as="span" />
                  </Link>
                  {item.due_date && <span className="digest-meta">Due {formatDate(item.due_date)}</span>}
                </li>
              )
            })}
          </ul>
          {hiddenCount > 0 && <p className="muted">+{hiddenCount} more</p>}
        </>
      )}
    </section>
  )
}

function DigestPage() {
  const [weekStart, setWeekStart] = useState(() => toMonday(todayIso()))
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [preview, setPreview] = useState(null)
  const [previewLoading, setPreviewLoading] = useState('')
  const [sendingKey, setSendingKey] = useState('')

  useEffect(() => {
    let active = true
    getWeeklyDigest(weekStart)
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
  }, [weekStart, refreshKey])

  function ownerKey(owner) {
    return owner.person_id || owner.owner
  }

  async function handlePreviewSlack(owner) {
    const key = ownerKey(owner)
    setPreviewLoading(key)
    setError('')
    try {
      const result = await previewDigestSlack({
        weekStart: data.week_start,
        personId: owner.person_id,
        owner: owner.owner,
      })
      setPreview({ ...result, key })
    } catch (reason) {
      setError(reason.message)
    } finally {
      setPreviewLoading('')
    }
  }

  async function handleConfirmSend(owner, retry = false) {
    const key = ownerKey(owner)
    setSendingKey(key)
    setError('')
    try {
      await sendDigestSlack({
        weekStart: data.week_start,
        personId: owner.person_id,
        owner: owner.owner,
        confirm: true,
        retry,
      })
      setPreview(null)
      setRefreshKey((k) => k + 1)
    } catch (reason) {
      setError(reason.message)
    } finally {
      setSendingKey('')
    }
  }

  function shiftWeek(offset) {
    const date = new Date(`${weekStart}T12:00:00Z`)
    date.setUTCDate(date.getUTCDate() + offset * 7)
    setLoading(true)
    setWeekStart(date.toISOString().slice(0, 10))
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <Breadcrumb section="Workspace" page="Weekly digest" />
          <h1>Weekly digest</h1>
          <p className="page-description">
            Deterministic facts from persisted tasks, meeting decisions, and comparisons.
          </p>
        </div>
      </header>

      <div className="digest-controls" role="group" aria-label="Digest week">
        <button className="button button-secondary" type="button" onClick={() => shiftWeek(-1)}>
          Previous week
        </button>
        <input
          className="digest-week-input"
          type="date"
          value={weekStart}
          onChange={(event) => {
            if (event.target.value) {
              setLoading(true)
              setWeekStart(toMonday(event.target.value))
            }
          }}
          aria-label="Week containing date"
        />
        <button className="button button-secondary" type="button" onClick={() => shiftWeek(1)}>
          Next week
        </button>
      </div>

      {error && <div className="notice notice-error" role="alert"><p>{error}</p></div>}
      {loading ? (
        <LoadingSkeleton label="Loading weekly digest…" rows={3} />
      ) : data ? (
        <>
          <p className="muted">
            {formatDate(data.week_start)} – {formatDate(data.week_end)} · {data.timezone}
          </p>
          {data.owners.length === 0 ? (
            <div className="empty-state">
              <h2>No digest activity</h2>
              <p>No persisted tasks or meeting decisions fall in this week.</p>
            </div>
          ) : (
            <div className="digest-owner-grid stagger-list">
              {data.owners.map((owner) => {
                const key = ownerKey(owner)
                const delivery = owner.delivery
                const isPreviewOpen = preview && preview.key === key
                return (
                  <article className="digest-owner-card" key={key}>
                    <div className="digest-card-header">
                      <h2>{owner.owner}</h2>
                      {data.slack_configured && delivery?.status !== 'sent' && (
                        <button
                          className="button button-secondary"
                          type="button"
                          onClick={() => handlePreviewSlack(owner)}
                          disabled={previewLoading === key || sendingKey === key}
                        >
                          {previewLoading === key ? 'Preparing…' : 'Send digest to Slack'}
                        </button>
                      )}
                    </div>
                    {delivery && (
                      <p className="muted" role="status">
                        Slack: {delivery.status}
                        {delivery.channel ? ` (${delivery.channel === 'slack_dm' ? 'DM' : 'webhook'})` : ''}
                        {delivery.last_error ? ` — ${delivery.last_error}` : ''}
                        {delivery.status === 'failed' && data.slack_configured && (
                          <>
                            {' '}
                            <button
                              className="button button-secondary"
                              type="button"
                              onClick={() => handleConfirmSend(owner, true)}
                              disabled={sendingKey === key}
                            >
                              {sendingKey === key ? 'Retrying…' : 'Retry Slack'}
                            </button>
                          </>
                        )}
                      </p>
                    )}
                    {isPreviewOpen && (
                      <div className="settings-card" role="region" aria-label={`Slack preview for ${owner.owner}`}>
                        <p className="muted">
                          Channel: {preview.channel === 'slack_dm' ? 'Direct message (DM)' : preview.channel === 'slack_webhook' ? 'Incoming webhook' : 'Not deliverable'}
                        </p>
                        <pre>{preview.message}</pre>
                        <div className="digest-controls">
                          <button
                            className="button button-primary"
                            type="button"
                            onClick={() => handleConfirmSend(owner)}
                            disabled={sendingKey === key || preview.channel === 'none'}
                          >
                            {sendingKey === key ? 'Sending…' : 'Confirm & send'}
                          </button>
                          <button
                            className="button button-secondary"
                            type="button"
                            onClick={() => setPreview(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}
                    <ItemList title="Assigned" items={owner.assigned} />
                    <ItemList title="Completed" items={owner.completed} />
                    <ItemList title="Pending" items={owner.pending} />
                    <ItemList title="Upcoming deadlines" items={owner.upcoming} />
                    <ItemList title="Overdue" items={owner.overdue} />
                    <ItemList title="Important decisions" items={owner.decisions} descriptionKey="decision" />
                    <ItemList title="Changed commitments" items={owner.changed_commitments} />
                    <ItemList title="Unresolved conflicts" items={owner.unresolved_conflicts} />
                  </article>
                )
              })}
            </div>
          )}
        </>
      ) : null}
    </section>
  )
}

export default DigestPage
