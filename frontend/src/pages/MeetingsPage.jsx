import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { listMeetings } from '../api/meetings.js'
import { useWorkspace } from '../auth/useWorkspace.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { DEFAULT_LIST_STEP, paginateItems } from '../components/textHelpers.js'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'

function formatDate(value) {
  if (!value) return 'Date not provided'
  return new Intl.DateTimeFormat('en', {
    dateStyle: 'medium',
    timeZone: 'UTC',
  }).format(new Date(`${value}T00:00:00Z`))
}

function statusLabel(status) {
  if (status === 'processing') return 'Processing'
  if (status === 'failed') return 'Failed'
  if (status === 'reviewed') return 'Reviewed'
  return 'Not analyzed'
}

function MeetingsPage() {
  const { activeWorkspace } = useWorkspace()
  const [meetings, setMeetings] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)
  const [visibleCount, setVisibleCount] = useState(DEFAULT_LIST_STEP)
  const reviewMeetings = meetings.filter((meeting) => (
    meeting.analysis_status === 'completed' && meeting.proposed_task_count > 0
  ))
  const proposedTaskCount = reviewMeetings.reduce(
    (total, meeting) => total + meeting.proposed_task_count,
    0,
  )
  const { visible: visibleMeetings, remaining: remainingMeetings } = paginateItems(meetings, visibleCount)

  useEffect(() => {
    let active = true
    listMeetings()
      .then((result) => {
        if (active) setMeetings(result)
      })
      .catch((reason) => {
        if (active) setError(reason.message)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
  }, [refreshKey])

  function retryLoading() {
    setLoading(true)
    setError('')
    setRefreshKey((key) => key + 1)
  }

  return (
    <section className="workspace-home">
      <header className="workspace-hero">
        <div className="workspace-intro">
          <Breadcrumb section="Workspace" page="Meetings" />
          <p className="eyebrow">MEETFLOW WORKSPACE</p>
          <h1>Meetings, with a clear next step.</h1>
          <p className="workspace-description">
            Keep decisions attached to their evidence. Review proposed actions, then choose what becomes a task.
          </p>
          <div className="workspace-actions">
            <Link className="button button-primary" to="/meetings/new">
              New meeting
            </Link>
            <Link className="button button-secondary" to="/tasks">
              View approved tasks
            </Link>
          </div>
        </div>

        <aside className="review-focus" aria-labelledby="review-focus-heading">
          <p className="eyebrow">NEXT STEP</p>
          <h2 id="review-focus-heading">Review queue</h2>
          {loading ? (
            <p className="muted" role="status">Loading your review queue…</p>
          ) : error ? (
            <div>
              <p className="muted">The review queue is unavailable until meetings load.</p>
              <button className="button button-secondary" onClick={retryLoading} type="button">
                Try again
              </button>
            </div>
          ) : reviewMeetings.length > 0 ? (
            <>
              <p className="review-focus-count">
                <strong>{reviewMeetings.length}</strong>
                <span>{reviewMeetings.length === 1 ? 'meeting' : 'meetings'} · {proposedTaskCount} proposed {proposedTaskCount === 1 ? 'task' : 'tasks'}</span>
              </p>
              <div className="review-focus-meeting">
                <span className="status-chip">Needs review</span>
                <h3 className="clamp-2-lines" title={reviewMeetings[0].title}>{reviewMeetings[0].title}</h3>
                <p className="muted">
                  {reviewMeetings[0].proposed_task_count} proposed {reviewMeetings[0].proposed_task_count === 1 ? 'action' : 'actions'} waiting for your decision.
                </p>
                <Link to={`/meetings/${reviewMeetings[0].id}`}>Continue review</Link>
              </div>
            </>
          ) : meetings.length > 0 ? (
            <div className="queue-empty">
              <p className="queue-empty-title">You’re caught up.</p>
              <p className="muted">There are no proposed actions waiting for review.</p>
              <Link to="/meetings/new">Add another meeting</Link>
            </div>
          ) : (
            <div className="queue-empty">
              <p className="queue-empty-title">No meetings yet</p>
              <p className="muted">No meetings yet, create your first meeting to extract decisions and actions.</p>
              <Link to="/meetings/new">Create your first meeting</Link>
            </div>
          )}
          <ol className="workspace-flow" aria-label="MeetFlow review flow">
            <li><span>01</span> Transcript</li>
            <li><span>02</span> Evidence review</li>
            <li><span>03</span> Approved tasks</li>
          </ol>
        </aside>
      </header>

      {error && (
        <div className="notice notice-error" role="alert">
          <p>Meetings could not be loaded: {error}</p>
          <button className="button button-secondary" onClick={retryLoading} type="button">
            Try again
          </button>
        </div>
      )}

      {loading ? (
        <LoadingSkeleton label="Loading meetings…" rows={3} />
      ) : meetings.length === 0 && !error ? (
        <div className="workspace-empty-state">
          <div className="empty-step-number">01</div>
          <div>
            <h2>No meetings yet, create your first meeting.</h2>
            <p>
              {activeWorkspace ? `${activeWorkspace.name} starts fresh.` : 'Start with a transcript.'}{' '}
              Paste a meeting transcript to surface decisions and possible actions with supporting quotes.
            </p>
            <Link className="button button-primary" to="/meetings/new">Create your first meeting</Link>
          </div>
        </div>
      ) : meetings.length > 0 ? (
        <section className="recent-meetings" aria-labelledby="recent-meetings-heading">
          <header className="recent-meetings-header">
            <div>
              <p className="eyebrow">YOUR RECORD</p>
              <h2 id="recent-meetings-heading">Recent meetings</h2>
              <p className="muted">Every outcome stays connected to its original conversation.</p>
            </div>
            <span className="meeting-count">
              {remainingMeetings > 0
                ? `Showing ${visibleMeetings.length} of ${meetings.length} saved`
                : `${meetings.length} saved`}
            </span>
          </header>
          <div className="table-wrap">
            <table className="responsive-table">
              <thead>
                <tr>
                  <th scope="col">Title</th>
                  <th scope="col">Date</th>
                  <th scope="col">Status</th>
                  <th scope="col">Proposed</th>
                  <th scope="col">Approved</th>
                  <th scope="col">Possible changes</th>
                </tr>
              </thead>
              <tbody className="stagger-list">
                {visibleMeetings.map((meeting) => (
                  <tr
                    className={meeting.analysis_status === 'completed' && meeting.proposed_task_count > 0 ? 'needs-review-row' : ''}
                    key={meeting.id}
                  >
                    <td data-label="Title">
                      <Link className="clamp-2-lines" title={meeting.title} to={`/meetings/${meeting.id}`}>
                        {meeting.title}
                      </Link>
                    </td>
                    <td className="mono" data-label="Date">{formatDate(meeting.meeting_date)}</td>
                    <td data-label="Status">
                      <span className="status-chip">
                        {meeting.analysis_status === 'completed'
                          ? meeting.proposed_task_count > 0 ? 'Needs review' : 'Reviewed'
                          : statusLabel(meeting.analysis_status)}
                      </span>
                    </td>
                    <td className="mono" data-label="Proposed">{meeting.proposed_task_count}</td>
                    <td className="mono" data-label="Approved">{meeting.approved_task_count}</td>
                    <td className="mono" data-label="Possible changes">{meeting.possible_change_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {remainingMeetings > 0 && (
            <div className="load-more-row">
              <button
                type="button"
                className="button button-secondary"
                onClick={() => setVisibleCount((current) => current + DEFAULT_LIST_STEP)}
              >
                Load more ({remainingMeetings} remaining)
              </button>
            </div>
          )}
        </section>
      ) : null}
    </section>
  )
}

export default MeetingsPage
