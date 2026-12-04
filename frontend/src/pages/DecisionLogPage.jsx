import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { listMeetings } from '../api/meetings.js'
import { getDecisionHistory, getDecisionLog } from '../api/decisions.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { CollapsibleText } from '../components/CollapsibleText.jsx'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'

const PAGE_SIZE = 15

function formatDate(value) {
  if (!value) return 'Date not provided'
  return new Intl.DateTimeFormat('en', {
    dateStyle: 'medium',
    timeZone: 'UTC',
  }).format(new Date(`${value}T00:00:00Z`))
}

function formatDateTime(value) {
  return new Intl.DateTimeFormat('en', {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(value))
}

function DecisionHistoryDetails({ decisionId }) {
  const [history, setHistory] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  async function loadHistory(event) {
    if (!event.currentTarget.open || history || loading) return
    setLoading(true)
    setError('')
    try {
      setHistory(await getDecisionHistory(decisionId))
    } catch (reason) {
      setError(reason.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <details className="decision-history" onToggle={loadHistory}>
      <summary>Decision and conflict history</summary>
      {loading && <p className="muted" role="status">Loading decision history…</p>}
      {error && <p className="field-error" role="alert">{error}</p>}
      {history && (
        <div className="decision-history-content">
          {history.audit.length === 0 ? (
            <p className="muted">No conflict resolutions have been recorded.</p>
          ) : (
            <ol className="decision-audit-list">
              {history.audit.map((entry) => (
                <li key={entry.id}>
                  <strong>{entry.choice.replaceAll('_', ' ')}</strong>
                  <span>{formatDateTime(entry.resolved_at)}</span>
                  <span>
                    New: {entry.previous_new_status} → {entry.new_new_status};
                    earlier: {entry.previous_earlier_status} → {entry.new_earlier_status}
                  </span>
                  {entry.note && <p>{entry.note}</p>}
                </li>
              ))}
            </ol>
          )}
          {history.findings.length > 0 && (
            <ul className="decision-history-findings">
              {history.findings.map((finding) => (
                <li key={finding.id}>
                  {finding.classification}: {finding.reason}
                  {finding.resolution_choice
                    ? ` · ${finding.resolution_choice.replaceAll('_', ' ')}`
                    : ''}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </details>
  )
}

function DecisionLogCard({ decision }) {
  const statusLabel = decision.status.replaceAll('_', ' ')
  return (
    <article className="decision-log-card" id={`decision-${decision.id}`}>
      <header className="decision-log-card-header">
        <CollapsibleText
          text={decision.text}
          lines={4}
          minChars={220}
          as="h2"
          className="decision-log-title"
        />
        <span
          className={`status-chip decision-status decision-status-${decision.status}`}
          title={statusLabel}
        >
          {statusLabel}
        </span>
      </header>
      {decision.status === 'superseded' && (
        <p className="decision-superseded-note">
          {decision.superseded_by_decision_id && decision.superseded_by_decision_text ? (
            <>
              Superseded by{' '}
              <Link to={`/decisions?decision_id=${encodeURIComponent(decision.superseded_by_decision_id)}`}>
                {decision.superseded_by_decision_text}
              </Link>
              {decision.superseded_by_date
                ? ` on ${formatDate(decision.superseded_by_date)}`
                : ''}
              .
            </>
          ) : (
            'This decision was superseded by a later decision.'
          )}
        </p>
      )}
      <blockquote className="evidence-quote decision-log-quote">
        <CollapsibleText text={decision.source_quote} lines={3} minChars={180} />
        <footer>Source: meeting transcript</footer>
      </blockquote>
      <div className="decision-log-metadata">
        <span title={decision.speaker_name || 'Speaker not identified'}>
          {decision.speaker_name || 'Speaker not identified'}
        </span>
        <span>{formatDate(decision.meeting_date)}</span>
        {decision.project_id && (
          <span className="metadata-chip" title={`Project: ${decision.project_id}`}>
            Project: {decision.project_id}
          </span>
        )}
        <Link className="clamp-2-lines" title={decision.meeting_title} to={`/meetings/${decision.meeting_id}`}>
          {decision.meeting_title}
        </Link>
      </div>
      <DecisionHistoryDetails decisionId={decision.id} />
    </article>
  )
}

function DecisionLogPage() {
  const [searchParams] = useSearchParams()
  const focusedDecisionId = searchParams.get('decision_id') || ''
  const [draft, setDraft] = useState({
    search: '',
    project: 'all',
    status: '',
    meeting_id: '',
  })
  const [filters, setFilters] = useState({
    search: '',
    project: 'all',
    status: '',
    meeting_id: '',
  })
  const [meetings, setMeetings] = useState([])
  const [items, setItems] = useState([])
  const [total, setTotal] = useState(0)
  const [pages, setPages] = useState(0)
  const [page, setPage] = useState(1)
  const [refreshKey, setRefreshKey] = useState(0)
  const [loadedQueryKey, setLoadedQueryKey] = useState('')
  const [error, setError] = useState('')
  const [meetingError, setMeetingError] = useState('')

  const query = useMemo(
    () => focusedDecisionId
      ? {
          page: 1,
          page_size: PAGE_SIZE,
          decision_id: focusedDecisionId,
        }
      : {
          page,
          page_size: PAGE_SIZE,
          search: filters.search,
          status: filters.status,
          meeting_id: filters.meeting_id,
          ...(filters.project === 'unscoped'
            ? { unscoped: true }
            : filters.project !== 'all'
              ? { project_id: filters.project }
              : {}),
        },
    [focusedDecisionId, filters, page],
  )
  const queryKey = `${JSON.stringify(query)}:${refreshKey}`
  const loading = loadedQueryKey !== queryKey

  useEffect(() => {
    let active = true
    listMeetings()
      .then((result) => {
        if (active) setMeetings(result)
      })
      .catch((reason) => {
        if (active) setMeetingError(reason.message)
      })
    return () => { active = false }
  }, [])

  useEffect(() => {
    let active = true
    getDecisionLog(query)
      .then((result) => {
        if (!active) return
        setItems((current) => {
          if (query.page <= 1) return result.items
          const seen = new Set(current.map((item) => item.id))
          return [...current, ...result.items.filter((item) => !seen.has(item.id))]
        })
        setTotal(result.total)
        setPages(result.pages)
        setError('')
      })
      .catch((reason) => {
        if (active) setError(reason.message)
      })
      .finally(() => {
        if (active) setLoadedQueryKey(queryKey)
      })
    return () => { active = false }
  }, [query, queryKey])

  function applyFilters(event) {
    event.preventDefault()
    setFilters({ ...draft, search: draft.search.trim() })
    setPage(1)
  }

  const projects = [...new Set(meetings.map((meeting) => meeting.project_id).filter(Boolean))]
    .sort((first, second) => first.localeCompare(second))

  return (
    <section className="decision-log-page" aria-labelledby="decision-log-heading">
      <header className="page-header">
        <div>
          <Breadcrumb section="Workspace" page="Decisions" />
          <p className="eyebrow">DECISION MEMORY</p>
          <h1 id="decision-log-heading">
            Decisions
            {total > 0 && (
              <span className="header-count-muted">
                {' '}({items.length < total ? `${items.length} of ${total}` : total})
              </span>
            )}
          </h1>
          <p className="page-description">
            A dated record of decisions, their source evidence, and later resolutions.
          </p>
        </div>
      </header>

      {focusedDecisionId && (
        <p className="decision-focus-note">
          Viewing the replacement decision.
          {' '}
          <Link to="/decisions">Return to the full decision log</Link>
        </p>
      )}

      <form className="decision-log-filters" onSubmit={applyFilters}>
        <div className="field decision-search-field">
          <label htmlFor="decision-search">Search decisions and quotes</label>
          <input
            id="decision-search"
            type="search"
            value={draft.search}
            onChange={(event) => setDraft({ ...draft, search: event.target.value })}
            maxLength={200}
            disabled={Boolean(focusedDecisionId)}
          />
        </div>
        <div className="field">
          <label htmlFor="decision-project">Project</label>
          <select
            id="decision-project"
            value={draft.project}
            onChange={(event) => setDraft({ ...draft, project: event.target.value })}
            disabled={Boolean(focusedDecisionId)}
          >
            <option value="all">All projects</option>
            <option value="unscoped">Unscoped</option>
            {projects.map((project) => <option key={project} value={project}>{project}</option>)}
          </select>
        </div>
        <div className="field">
          <label htmlFor="decision-status">Status</label>
          <select
            id="decision-status"
            value={draft.status}
            onChange={(event) => setDraft({ ...draft, status: event.target.value })}
            disabled={Boolean(focusedDecisionId)}
          >
            <option value="">All statuses</option>
            {['active', 'superseded', 'excepted', 'rejected'].map((status) => (
              <option key={status} value={status}>{status}</option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="decision-meeting">Meeting</label>
          <select
            id="decision-meeting"
            value={draft.meeting_id}
            onChange={(event) => setDraft({ ...draft, meeting_id: event.target.value })}
            disabled={Boolean(focusedDecisionId)}
          >
            <option value="">All meetings</option>
            {meetings.map((meeting) => (
              <option key={meeting.id} value={meeting.id}>{meeting.title}</option>
            ))}
          </select>
        </div>
        <button
          className="button button-primary decision-filter-submit"
          type="submit"
          disabled={Boolean(focusedDecisionId)}
        >
          Apply filters
        </button>
      </form>

      {meetingError && (
        <p className="muted" role="status">
          Meeting filter options could not be loaded: {meetingError}
        </p>
      )}
      {!loading && error && (
        <div className="notice notice-error" role="alert">
          <p>Decision log could not be loaded: {error}</p>
          <button
            className="button button-secondary"
            type="button"
            onClick={() => setRefreshKey((current) => current + 1)}
          >
            Retry
          </button>
        </div>
      )}
      {loading && page === 1 ? (
        <LoadingSkeleton label="Loading decision log…" rows={3} />
      ) : !error && items.length === 0 ? (
        <p className="decision-log-empty">No decisions match these filters.</p>
      ) : !error ? (
        <>
          <p className="decision-log-count">
            {items.length < total
              ? `Showing ${items.length} of ${total} decisions`
              : `${total} ${total === 1 ? 'decision' : 'decisions'}`}
          </p>
          <div className="decision-log-list stagger-list">
            {items.map((decision) => (
              <DecisionLogCard key={decision.id} decision={decision} />
            ))}
          </div>
          {page < pages && items.length < total && (
            <div className="load-more-row">
              <button
                className="button button-secondary"
                type="button"
                disabled={loading}
                onClick={() => setPage((current) => current + 1)}
              >
                {loading ? 'Loading…' : `Load more (${total - items.length} remaining)`}
              </button>
            </div>
          )}
        </>
      ) : null}
    </section>
  )
}

export default DecisionLogPage
