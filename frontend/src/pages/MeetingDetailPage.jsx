import { useCallback, useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { CollapsibleText } from '../components/CollapsibleText.jsx'
import { paginateItems } from '../components/textHelpers.js'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'
import {
  approveTask,
  analyzeMeeting,
  compareMeeting,
  getMeetingConflicts,
  getMeeting,
  getMeetingComparisons,
  getMeetingTasks,
  rejectTask,
  removeProposedTask,
  saveComparisonDecision,
  retryConflictDetection,
  resolveConflict,
  undoTaskReview,
  updateMeetingProject,
  updateProposedTask,
} from '../api/meetings.js'
import {
  CONFLICT_RESOLUTION_OPTIONS,
  formatDisplayDate,
  normalizeDecisionKey,
  parseCalendarDateInput,
  resolveAndRefreshConflict,
} from './conflictRefresh.js'
import { getDecisionLog } from '../api/decisions.js'
import { createPerson } from '../api/people.js'
import { filterLegacyDecisionComparisons } from './uxConsistency.js'

const comparisonLabels = {
  possible_deadline_change: 'Possible deadline change',
  possible_owner_change: 'Possible owner change',
  possible_scope_change: 'Possible scope change',
  possible_conflict: 'Possible conflict',
  possible_duplicate: 'Possible duplicate',
  possibly_related: 'Possibly related',
  reaffirmation: 'Reaffirmation',
  unclear: 'Unclear relationship',
}

const DETAIL_LIST_STEP = 10
const AI_DAILY_LIMIT_MESSAGE = 'AI daily limit reached, try again later'

function ReviewTaskEvidence({ text }) {
  return (
    <div className="task-evidence">
      <EvidenceQuote text={text} />
    </div>
  )
}

function SpeakerChip({ speakerName, status }) {
  const label = status === 'ambiguous'
    ? 'Speaker unclear'
    : speakerName
      ? `Speaker: ${speakerName}`
      : 'Speaker not identified'

  return (
    <span className={speakerName ? 'metadata-chip' : 'metadata-chip unknown'} title={label}>
      {label}
    </span>
  )
}

function MeetingProjectEditor({ meeting, onUpdated }) {
  const [projectId, setProjectId] = useState(meeting.project_id || '')
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  async function saveProject(event) {
    event.preventDefault()
    setSaving(true)
    setError('')
    try {
      const updated = await updateMeetingProject(
        meeting.id,
        projectId.trim() || null,
      )
      onUpdated(updated)
    } catch (reason) {
      setError(reason.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <form className="meeting-project-form" onSubmit={saveProject}>
      <label htmlFor="meeting-project-id">Project</label>
      <input
        id="meeting-project-id"
        value={projectId}
        onChange={(event) => setProjectId(event.target.value)}
        maxLength={200}
        placeholder="No project scope"
      />
      <button className="button button-secondary" type="submit" disabled={saving}>
        {saving ? 'Saving…' : 'Save project'}
      </button>
      {error && <p className="field-error" role="alert">{error}</p>}
    </form>
  )
}

function MeetingDetailPage() {
  const { meetingId } = useParams()
  const location = useLocation()
  const [mobileTab, setMobileTab] = useState('review')
  const [meeting, setMeeting] = useState(null)
  const [loadedMeetingId, setLoadedMeetingId] = useState('')
  const [error, setError] = useState('')
  const [analysisError, setAnalysisError] = useState(
    location.state?.analysisError || '',
  )
  const [analyzing, setAnalyzing] = useState(false)
  const [comparisons, setComparisons] = useState(null)
  const [comparisonError, setComparisonError] = useState('')
  const [comparing, setComparing] = useState(false)
  const [conflicts, setConflicts] = useState(null)
  const [conflictError, setConflictError] = useState('')
  const [conflictRetrying, setConflictRetrying] = useState(false)
  const [resolvingFindingId, setResolvingFindingId] = useState('')
  const [decisionStatuses, setDecisionStatuses] = useState({})
  const [tasks, setTasks] = useState([])
  const [tasksLoadedMeetingId, setTasksLoadedMeetingId] = useState('')
  const [tasksError, setTasksError] = useState('')
  const [taskError, setTaskError] = useState('')
  const [taskAnnouncement, setTaskAnnouncement] = useState('')
  const [busyTaskId, setBusyTaskId] = useState('')
  const [undoAction, setUndoAction] = useState(null)
  const [busyComparisonId, setBusyComparisonId] = useState('')
  const [selectedTaskIds, setSelectedTaskIds] = useState([])
  const [bulkApproving, setBulkApproving] = useState(false)
  const [comparisonsVisible, setComparisonsVisible] = useState(DETAIL_LIST_STEP)
  const [conflictsVisible, setConflictsVisible] = useState(DETAIL_LIST_STEP)
  const [decisionsVisible, setDecisionsVisible] = useState(DETAIL_LIST_STEP)
  const [proposedVisible, setProposedVisible] = useState(DETAIL_LIST_STEP)
  const [approvedVisible, setApprovedVisible] = useState(DETAIL_LIST_STEP)

  const runComparison = useCallback(async (isActive = () => true) => {
    setComparing(true)
    setComparisonError('')
    try {
      const result = await compareMeeting(meetingId)
      if (isActive()) setComparisons(result)
    } catch (reason) {
      if (isActive()) setComparisonError(reason.message)
    } finally {
      if (isActive()) setComparing(false)
    }
  }, [meetingId])

  useEffect(() => {
    if (meeting?.analysis_status !== 'completed') return undefined

    let active = true
    getMeetingTasks(meetingId)
      .then((result) => {
        if (active) {
          setTasks(result)
          setTasksError('')
          setTaskError('')
          setSelectedTaskIds([])
          setUndoAction(null)
          setTasksLoadedMeetingId(meetingId)
        }
      })
      .catch((reason) => {
        if (active) {
          setTasks([])
          setSelectedTaskIds([])
          setUndoAction(null)
          setTasksError(reason.message)
          setTasksLoadedMeetingId(meetingId)
        }
      })
    return () => { active = false }
  }, [meetingId, meeting?.analysis_status])

  useEffect(() => {
    let active = true
    getMeeting(meetingId)
      .then((result) => {
        if (active) {
          setMeeting(result)
          setError('')
        }
      })
      .catch((reason) => {
        if (active) setError(reason.message)
      })
      .finally(() => {
        if (active) setLoadedMeetingId(meetingId)
      })
    return () => { active = false }
  }, [meetingId])

  useEffect(() => {
    if (meeting?.analysis_status !== 'completed') return undefined

    let active = true
    async function loadComparisons() {
      try {
        const result = await getMeetingComparisons(meetingId)
        if (!active) return
        setComparisons(result)
        if (result.status === 'not_started') {
          await runComparison(() => active)
        }
      } catch (reason) {
        if (active) setComparisonError(reason.message)
      }
    }

    loadComparisons()
    return () => { active = false }
  }, [meetingId, meeting?.analysis_status, runComparison])

  useEffect(() => {
    if (meeting?.analysis_status !== 'completed') return undefined

    let active = true
    getMeetingConflicts(meetingId)
      .then((result) => {
        if (active) {
          setConflicts(result)
          setConflictError('')
        }
      })
      .catch((reason) => {
        if (active) setConflictError(reason.message)
      })
    getDecisionLog({ meeting_id: meetingId, page_size: 100 })
      .then((result) => {
        if (active) {
          const map = {}
          for (const item of result.items || []) {
            map[normalizeDecisionKey(item.text)] = item.status
          }
          setDecisionStatuses(map)
        }
      })
      .catch(() => {})
    return () => { active = false }
  }, [meetingId, meeting?.analysis_status])

  useEffect(() => {
    if (!undoAction) return undefined
    const timer = window.setTimeout(
      () => setUndoAction(null),
      Math.max(0, undoAction.expiresAt - Date.now()),
    )
    return () => window.clearTimeout(timer)
  }, [undoAction])

  async function handleAnalyze() {
    setAnalyzing(true)
    setAnalysisError('')
    try {
      const analysis = await analyzeMeeting(meetingId)
      setMeeting((current) => ({
        ...current,
        analysis,
        analysis_status: 'completed',
      }))
    } catch (reason) {
      setAnalysisError(reason.message)
      setMeeting((current) => ({
        ...current,
        analysis: null,
        analysis_status: 'failed',
      }))
    } finally {
      setAnalyzing(false)
    }
  }

  async function handleTaskAction(task, action) {
    setBusyTaskId(task.id)
    setTaskError('')
    setTaskAnnouncement('')
    try {
      const updated = action === 'approve'
        ? await approveTask(meetingId, task.id)
        : action === 'reject'
          ? await rejectTask(meetingId, task.id)
          : await removeProposedTask(meetingId, task.id)
      setTasks((current) => current.map((item) => item.id === task.id ? updated : item))
      setSelectedTaskIds((current) => current.filter((id) => id !== task.id))
      setTaskAnnouncement(
        action === 'approve'
          ? `${task.description} approved and added to Tasks.`
          : action === 'reject'
            ? `${task.description} rejected. It will not be tracked.`
            : `${task.description} removed from proposals. Undo is available for 10 seconds.`,
      )
      if (action !== 'reject') {
        setUndoAction({
          taskIds: [task.id],
          descriptions: [task.description],
          action,
          expiresAt: Date.now() + 10000,
        })
      }
    } catch (reason) {
      setTaskError(reason.message)
    } finally {
      setBusyTaskId('')
    }
  }

  async function handleAddToRoster(name) {
    setTaskError('')
    try {
      await createPerson({ display_name: name })
      const refreshed = await getMeetingTasks(meetingId)
      setTasks(refreshed)
      setTaskAnnouncement(`Added ${name} to roster.`)
    } catch (reason) {
      setTaskError(reason.message)
    }
  }

  async function handleApproveSelected() {
    const selected = tasks.filter((task) => (
      task.approval_status === 'proposed'
      && !(task.deadline_certainty === 'ambiguous' && !task.due_date)
      && selectedTaskIds.includes(task.id)
    ))
    if (selected.length === 0) return

    setBulkApproving(true)
    setTaskError('')
    setTaskAnnouncement('')
    const approved = []
    let failure = null
    for (const task of selected) {
      try {
        approved.push(await approveTask(meetingId, task.id))
      } catch (reason) {
        failure = reason
        break
      }
    }

    if (approved.length > 0) {
      const approvedIds = new Set(approved.map((task) => task.id))
      setTasks((current) => current.map((task) => (
        approvedIds.has(task.id)
          ? approved.find((approvedTask) => approvedTask.id === task.id)
          : task
      )))
      setSelectedTaskIds((current) => current.filter((id) => !approvedIds.has(id)))
      setUndoAction({
        taskIds: approved.map((task) => task.id),
        descriptions: approved.map((task) => task.description),
        action: 'approve',
        expiresAt: Date.now() + 10000,
      })
      setTaskAnnouncement(
        `${approved.length} ${approved.length === 1 ? 'task' : 'tasks'} approved and added to Tasks.`,
      )
    }
    if (failure) {
      setTaskError(
        `Approved ${approved.length} of ${selected.length} selected tasks. The remaining proposals were not approved. ${failure.message}`,
      )
    }
    setBulkApproving(false)
  }

  async function handleEditTask(taskId, updates) {
    setBusyTaskId(taskId)
    setTaskError('')
    try {
      const updated = await updateProposedTask(meetingId, taskId, updates)
      setTasks((current) => current.map((item) => item.id === taskId ? updated : item))
      return true
    } catch (reason) {
      setTaskError(reason.message)
      return false
    } finally {
      setBusyTaskId('')
    }
  }

  async function handleUndo() {
    if (!undoAction || undoAction.expiresAt < Date.now()) {
      setUndoAction(null)
      return
    }
    setBusyTaskId('undo')
    setTaskError('')
    const restored = []
    for (const taskId of undoAction.taskIds) {
      try {
        restored.push(await undoTaskReview(meetingId, taskId))
      } catch (reason) {
        if (restored.length > 0) {
          const restoredIds = new Set(restored.map((task) => task.id))
          setTasks((current) => current.map((task) => (
            restoredIds.has(task.id)
              ? restored.find((restoredTask) => restoredTask.id === task.id)
              : task
          )))
          setTaskAnnouncement(
            `${restored.length} ${restored.length === 1 ? 'task' : 'tasks'} returned to Proposed.`,
          )
          setUndoAction((current) => {
            if (!current) return current
            return {
              ...current,
              taskIds: current.taskIds.filter((id) => !restoredIds.has(id)),
              descriptions: current.descriptions.filter(
                (_, index) => !restoredIds.has(current.taskIds[index]),
              ),
            }
          })
        }
        setTaskError(`Some tasks could not be undone. ${reason.message}`)
        setBusyTaskId('')
        return
      }
    }
    const restoredIds = new Set(restored.map((task) => task.id))
    setTasks((current) => current.map((task) => (
      restoredIds.has(task.id)
        ? restored.find((restoredTask) => restoredTask.id === task.id)
        : task
    )))
    setUndoAction(null)
    setBusyTaskId('')
  }

  async function handleComparisonDecision(comparisonId, decision) {
    setBusyComparisonId(comparisonId)
    setComparisonError('')
    try {
      const result = await saveComparisonDecision(meetingId, comparisonId, decision)
      setComparisons(result)
    } catch (reason) {
      setComparisonError(reason.message)
    } finally {
      setBusyComparisonId('')
    }
  }

  async function handleRetryConflictDetection() {
    setConflictRetrying(true)
    setConflictError('')
    try {
      setConflicts(await retryConflictDetection(meetingId))
    } catch (reason) {
      setConflictError(reason.message)
    } finally {
      setConflictRetrying(false)
    }
  }

  async function handleResolveConflict(findingId, choice) {
    setResolvingFindingId(findingId)
    setConflictError('')
    setTasksError('')
    try {
      const result = await resolveAndRefreshConflict({
        resolve: () => resolveConflict(findingId, choice),
        loadConflicts: () => getMeetingConflicts(meetingId),
        loadTasks: () => getMeetingTasks(meetingId),
      })
      if (result.conflictsLoaded) setConflicts(result.conflicts)
      setConflictError(result.conflictError)
      if (result.tasksLoaded) setTasks(result.tasks)
      setTasksError(result.tasksError)
      setTasksLoadedMeetingId(meetingId)
      getDecisionLog({ meeting_id: meetingId, page_size: 100 })
        .then((logResult) => {
          const map = {}
          for (const item of logResult.items || []) {
            map[normalizeDecisionKey(item.text)] = item.status
          }
          setDecisionStatuses(map)
        })
        .catch(() => {})
    } catch (reason) {
      setConflictError(reason.message)
    } finally {
      setResolvingFindingId('')
    }
  }

  if (loadedMeetingId !== meetingId) return <LoadingSkeleton label="Loading meeting…" rows={3} />
  if (error) {
    return (
      <div className="notice notice-error" role="alert">
        <p>Meeting could not be loaded: {error}</p>
        <Link to="/meetings">Back to meetings</Link>
      </div>
    )
  }
  if (!meeting) return null

  const isComplete = meeting.analysis_status === 'completed' && meeting.analysis
  const currentTasks = tasksLoadedMeetingId === meetingId ? tasks : []
  const proposedTasks = currentTasks.filter((task) => task.approval_status === 'proposed')
  const hasDecisionConflictFindings = Boolean(conflicts?.findings?.length)
  const legacyComparisons = filterLegacyDecisionComparisons(
    comparisons?.items || [],
    hasDecisionConflictFindings,
  )
  const showPossibleChanges = !(
    hasDecisionConflictFindings
    && comparisons?.status === 'completed'
    && legacyComparisons.length === 0
  )
  const consistentFindings = (conflicts?.findings || []).filter(
    (finding) => finding.classification === 'consistent',
  )
  const actionableFindings = (conflicts?.findings || []).filter(
    (finding) => finding.classification !== 'consistent',
  )
  const conflictCheckError = conflicts?.error_code === 'rate_limited'
    ? AI_DAILY_LIMIT_MESSAGE
    : conflictError || (conflicts?.detection_status === 'failed'
      ? 'Conflict detection failed. The saved analysis is available; retry the check.'
      : '')
  const decisionCheckErrors = [
    comparisonError && `Earlier meetings could not be compared: ${comparisonError}`,
    conflictCheckError,
  ].filter(Boolean)
  const decisionCheckErrorMessage = decisionCheckErrors.includes(AI_DAILY_LIMIT_MESSAGE)
    ? AI_DAILY_LIMIT_MESSAGE
    : [...new Set(decisionCheckErrors)].join(' ')
  const hasFailedConflictCheck = Boolean(
    conflictError
    || conflicts?.detection_status === 'failed'
    || conflicts?.error_code,
  )
  const selectedProposalCount = proposedTasks.filter(
    (task) => selectedTaskIds.includes(task.id),
  ).length

  async function handleRetryDecisionChecks() {
    const retries = []
    if (comparisonError) retries.push(runComparison())
    if (hasFailedConflictCheck) retries.push(handleRetryConflictDetection())
    await Promise.all(retries)
  }

  return (
    <article className="meeting-detail-layout">
      <div className="mobile-review-tabs" role="tablist" aria-label="Meeting details">
        <button
          id="review-tab"
          className={mobileTab === 'review' ? 'mobile-review-tab active' : 'mobile-review-tab'}
          type="button"
          role="tab"
          aria-selected={mobileTab === 'review'}
          aria-controls="review-tab-panel"
          onClick={() => setMobileTab('review')}
        >
          Review
        </button>
        <button
          id="transcript-tab"
          className={mobileTab === 'transcript' ? 'mobile-review-tab active' : 'mobile-review-tab'}
          type="button"
          role="tab"
          aria-selected={mobileTab === 'transcript'}
          aria-controls="transcript-tab-panel"
          onClick={() => setMobileTab('transcript')}
        >
          Transcript
        </button>
      </div>
      <aside
        id="transcript-tab-panel"
        className="transcript-panel"
        aria-labelledby="transcript-tab transcript-heading"
        aria-label="Meeting transcript"
        role="tabpanel"
        data-mobile-active={mobileTab === 'transcript'}
      >
        <h2 id="transcript-heading">Transcript</h2>
        <CollapsibleText
          text={meeting.transcript}
          lines={4}
          minChars={260}
          defaultExpanded={false}
          moreLabel="Show full transcript"
          lessLabel="Hide full transcript"
          className="transcript-content"
        />
      </aside>
      <div
        id="review-tab-panel"
        className="meeting-review-content"
        aria-labelledby="review-tab"
        role="tabpanel"
        data-mobile-active={mobileTab === 'review'}
      >
        <header className="page-header">
          <div>
            <Breadcrumb section="Workspace" page="Meeting details" />
            <h1>{meeting.title}</h1>
            <p className="page-description">
              {meeting.meeting_date || 'Date not provided'}
              <span className="status-chip detail-status">
                {isComplete
                  ? tasksLoadedMeetingId === meetingId
                    && !tasksError
                    && tasks.every((task) => task.approval_status !== 'proposed')
                    ? 'Reviewed'
                    : 'Needs review'
                  : meeting.analysis_status === 'failed'
                    ? 'Analysis failed'
                    : 'Not analyzed'}
              </span>
              {isComplete && (
                <span className="status-chip attention-chip conflict-header-count" role="status" aria-live="polite">
                  {conflicts
                    && conflicts.detection_status !== 'failed'
                    ? `${conflicts.unresolved_count} unresolved conflict${conflicts.unresolved_count === 1 ? '' : 's'}`
                    : conflictError || conflicts?.detection_status === 'failed'
                      ? 'Conflict check unavailable'
                      : 'Checking conflicts…'}
                </span>
              )}
            </p>
            <MeetingProjectEditor
              key={meeting.id}
              meeting={meeting}
              onUpdated={(updated) => setMeeting((current) => ({
                ...current,
                project_id: updated.project_id,
              }))}
            />
          </div>
        </header>

      {!isComplete && (
        <section className="analysis-prompt" aria-busy={analyzing}>
          {analysisError ? (
            <div className="notice notice-error" role="alert">
              <p>{analysisError}</p>
              <p>The meeting is saved, but no analysis result was saved.</p>
              <button
                className="button button-primary"
                type="button"
                onClick={handleAnalyze}
                disabled={analyzing}
              >
                {analyzing ? 'Retrying analysis…' : 'Retry analysis'}
              </button>
            </div>
          ) : analyzing ? (
            <p className="progress-note" role="status" aria-live="polite">
              Groq is analyzing the saved transcript. No result is shown until validation succeeds.
            </p>
          ) : (
            <>
              <p>
                {meeting.analysis_status === 'failed'
                  ? 'Analysis did not complete. The saved transcript is unchanged.'
                  : 'Extract a structured summary, decisions, action items, and transcript evidence.'}
              </p>
              <button className="button button-primary" type="button" onClick={handleAnalyze}>
                {meeting.analysis_status === 'failed'
                  ? 'Retry analysis'
                  : 'Extract decisions and actions'}
              </button>
            </>
          )}
        </section>
      )}

      {isComplete && (
        <div className="analysis-results">
          {decisionCheckErrorMessage && (
            <div className="notice notice-error" role="alert">
              <p>{decisionCheckErrorMessage}</p>
              <button
                className="button button-secondary"
                type="button"
                onClick={handleRetryDecisionChecks}
                disabled={comparing || conflictRetrying}
              >
                {comparing || conflictRetrying ? 'Retrying…' : 'Retry'}
              </button>
            </div>
          )}
          <section className="detail-section" aria-labelledby="summary-heading">
            <h2 id="summary-heading">Summary</h2>
            <CollapsibleText
              text={meeting.analysis.summary}
              lines={4}
              minChars={240}
              className="summary-text"
            />
          </section>
          {showPossibleChanges && (
          <section className="detail-section" aria-labelledby="comparisons-heading">
            <h2 id="comparisons-heading">
              Possible changes
              {legacyComparisons.length > 0 && (
                <span className="header-count-muted"> ({legacyComparisons.length})</span>
              )}
            </h2>
            {comparing && (
              <p className="muted" role="status">Checking earlier meetings…</p>
            )}
            {comparisons?.status === 'processing' && !comparing && (
              <p className="muted" role="status">Checking earlier meetings…</p>
            )}
            {comparisons?.status === 'completed' && legacyComparisons.length === 0 && (
              <p className="muted">
                {hasDecisionConflictFindings && comparisons.items.length > 0
                  ? 'Decision changes are shown in Decision conflict checks below.'
                  : comparisons.earlier_meetings_count === 0
                  ? 'No earlier meetings to compare.'
                  : comparisons.analyzed_earlier_meetings_count === 0
                    ? 'Earlier meetings need analysis before they can be compared.'
                    : 'No earlier commitments appear to change.'}
              </p>
            )}
            {(() => {
              const { visible, remaining } = paginateItems(legacyComparisons, comparisonsVisible)
              return (
                <>
                  {visible.map((comparison) => (
                    <ComparisonCard
                      key={comparison.id}
                      comparison={comparison}
                      busy={busyComparisonId === comparison.id}
                      onDecision={handleComparisonDecision}
                    />
                  ))}
                  {remaining > 0 && (
                    <div className="load-more-row">
                      <button
                        type="button"
                        className="button button-secondary button-sm"
                        onClick={() => setComparisonsVisible((c) => c + DETAIL_LIST_STEP)}
                      >
                        Load more ({remaining} remaining)
                      </button>
                    </div>
                  )}
                </>
              )
            })()}
          </section>
          )}
          <section className="detail-section" aria-labelledby="decision-conflicts-heading">
            <h2 id="decision-conflicts-heading">
              Decision conflict checks
              {conflicts?.findings?.length > 0 && (
                <span className="header-count-muted"> ({conflicts.findings.length})</span>
              )}
            </h2>
            {conflicts === null && !conflictError && (
              <p className="muted" role="status">Loading conflict review…</p>
            )}
              {conflicts?.detection_status === 'processing' && (
                <p className="muted" role="status">Checking decisions against earlier meetings…</p>
              )}
              {conflicts?.detection_status === 'pending' && (
                <button
                  className="button button-secondary"
                  type="button"
                  onClick={handleRetryConflictDetection}
                  disabled={conflictRetrying}
                >
                  {conflictRetrying ? 'Checking…' : 'Run conflict check'}
                </button>
              )}
              {conflicts?.unresolved_count > 0 && (
                <p className="status-chip attention-chip">
                  {conflicts.unresolved_count} unresolved decision conflict
                  {conflicts.unresolved_count === 1 ? '' : 's'}
                </p>
              )}
              {conflicts?.findings.length === 0
                && conflicts.detection_status === 'completed' && (
                  <p className="muted">No related earlier decisions were flagged.</p>
              )}
              {consistentFindings.length > 0 && (
                <details className="consistent-findings">
                  <summary>
                    {consistentFindings.length} consistent (no action needed)
                  </summary>
                  {consistentFindings.map((finding) => (
                    <DecisionConflictCard
                      key={finding.id}
                      finding={finding}
                      busy={resolvingFindingId === finding.id}
                      onResolve={handleResolveConflict}
                    />
                  ))}
                </details>
              )}
              {(() => {
                const { visible, remaining } = paginateItems(actionableFindings, conflictsVisible)
                return (
                  <>
                    {visible.map((finding) => (
                      <DecisionConflictCard
                        key={finding.id}
                        finding={finding}
                        busy={resolvingFindingId === finding.id}
                        onResolve={handleResolveConflict}
                      />
                    ))}
                    {remaining > 0 && (
                      <div className="load-more-row">
                        <button
                          type="button"
                          className="button button-secondary button-sm"
                          onClick={() => setConflictsVisible((c) => c + DETAIL_LIST_STEP)}
                        >
                          Load more ({remaining} remaining)
                        </button>
                      </div>
                    )}
                  </>
                )
              })()}
          </section>
          <section className="detail-section" aria-labelledby="decisions-heading">
            <h2 id="decisions-heading">
              Decisions
              {meeting.analysis.decisions.length > 0 && (
                <span className="header-count-muted"> ({meeting.analysis.decisions.length})</span>
              )}
            </h2>
            {meeting.analysis.decisions.length === 0 ? (
              <p className="muted">No decisions found in this transcript.</p>
            ) : (
              (() => {
                const { visible, remaining } = paginateItems(meeting.analysis.decisions, decisionsVisible)
                return (
                  <>
                    <ul className="analysis-list">
                      {visible.map((decision, index) => {
                        const decisionStatus = decisionStatuses[normalizeDecisionKey(decision.decision)]
                        return (
                          <li className="analysis-item" key={`${decision.evidence_text}-${index}`}>
                            <CollapsibleText text={decision.decision} lines={4} minChars={220} as="h3" />
                            <div className="metadata-chips">
                              <SpeakerChip
                                speakerName={decision.speaker_name}
                                status={decision.speaker_attribution_status}
                              />
                              {decisionStatus && (
                                <span
                                  className={`status-chip decision-status decision-status-${decisionStatus}`}
                                  title={decisionStatus}
                                >
                                  {decisionStatus}
                                </span>
                              )}
                            </div>
                            <EvidenceQuote text={decision.evidence_text} />
                            <p className="confidence-label">Confidence: {decision.confidence}</p>
                          </li>
                        )
                      })}
                    </ul>
                    {remaining > 0 && (
                      <div className="load-more-row">
                        <button
                          type="button"
                          className="button button-secondary button-sm"
                          onClick={() => setDecisionsVisible((c) => c + DETAIL_LIST_STEP)}
                        >
                          Load more ({remaining} remaining)
                        </button>
                      </div>
                    )}
                  </>
                )
              })()
            )}
          </section>
          <section className="detail-section" aria-labelledby="actions-heading">
            <div className="action-review-heading">
              <h2 id="actions-heading">
                Proposed action items
                {proposedTasks.length > 0 && (
                  <span className="header-count-muted"> ({proposedTasks.length})</span>
                )}
              </h2>
              {proposedTasks.length > 0 && (
                <button
                  className="button button-primary"
                  type="button"
                  onClick={handleApproveSelected}
                  disabled={selectedProposalCount === 0 || bulkApproving}
                >
                  {bulkApproving
                    ? 'Approving selected…'
                    : `Approve selected (${selectedProposalCount})`}
                </button>
              )}
            </div>
            <p className="sr-only" role="status" aria-live="polite">{taskAnnouncement}</p>
            {tasksLoadedMeetingId !== meetingId ? (
              <p className="muted" role="status">Loading saved task proposals…</p>
            ) : tasksError ? (
              <div className="notice notice-error" role="alert">
                <p>Saved task proposals could not be loaded: {tasksError}</p>
                <button
                  className="button button-secondary"
                  type="button"
                  onClick={() => {
                    setTasksLoadedMeetingId('')
                    setTasksError('')
                    getMeetingTasks(meetingId)
                      .then((result) => {
                        setTasks(result)
                        setTasksLoadedMeetingId(meetingId)
                      })
                      .catch((reason) => {
                        setTasksError(reason.message)
                        setTasksLoadedMeetingId(meetingId)
                      })
                  }}
                >
                  Retry loading tasks
                </button>
              </div>
            ) : (
              <>
                {taskError && <p className="field-error" role="alert">{taskError}</p>}
                {undoAction && (
                  <div className="undo-notice toast-enter" role="status">
                    <span>
                      {undoAction.action === 'approve'
                        ? `${undoAction.taskIds.length} ${undoAction.taskIds.length === 1 ? 'task' : 'tasks'} approved`
                        : `Task removed: ${undoAction.descriptions[0]}`}
                    </span>
                    <button
                      className="button button-secondary"
                      type="button"
                      disabled={busyTaskId === 'undo'}
                      onClick={handleUndo}
                    >
                      Undo
                    </button>
                  </div>
                )}
                {proposedTasks.length === 0 ? (
                  <p className="muted">No proposed actions are waiting for review.</p>
                ) : (
                  (() => {
                    const { visible, remaining } = paginateItems(proposedTasks, proposedVisible)
                    return (
                      <>
                        <ul className="analysis-list stagger-list">
                          {visible.map((task) => (
                            <ReviewTaskCard
                              key={task.id}
                              task={task}
                              busy={busyTaskId === task.id || bulkApproving}
                              selected={selectedTaskIds.includes(task.id)}
                              onSelect={(checked) => setSelectedTaskIds((current) => (
                                checked
                                  ? [...current, task.id]
                                  : current.filter((id) => id !== task.id)
                              ))}
                              onAction={handleTaskAction}
                              onSave={handleEditTask}
                              onAddToRoster={handleAddToRoster}
                            />
                          ))}
                        </ul>
                        {remaining > 0 && (
                          <div className="load-more-row">
                            <button
                              type="button"
                              className="button button-secondary button-sm"
                              onClick={() => setProposedVisible((c) => c + DETAIL_LIST_STEP)}
                            >
                              Load more ({remaining} remaining)
                            </button>
                          </div>
                        )}
                      </>
                    )
                  })()
                )}
                {tasks.some((task) => task.approval_status === 'approved') && (
                  (() => {
                    const approvedList = tasks.filter((task) => task.approval_status === 'approved')
                    const { visible, remaining } = paginateItems(approvedList, approvedVisible)
                    return (
                      <section className="approved-preview" aria-labelledby="approved-preview-heading">
                        <div className="analysis-item-header">
                          <h3 id="approved-preview-heading">
                            Approved and tracked ({approvedList.length})
                          </h3>
                          <Link to="/tasks">View all tasks</Link>
                        </div>
                        <ul className="approved-preview-list">
                          {visible.map((task) => (
                            <li key={task.id}>
                              <CollapsibleText text={task.description} lines={2} minChars={140} as="span" />
                              <SpeakerChip
                                speakerName={task.speaker_name}
                                status={task.speaker_attribution_status}
                              />
                              <span className="status-chip" title={task.task_status.replace('_', ' ')}>
                                {task.task_status.replace('_', ' ')}
                              </span>
                            </li>
                          ))}
                        </ul>
                        {remaining > 0 && (
                          <div className="load-more-row">
                            <button
                              type="button"
                              className="button button-secondary button-sm"
                              onClick={() => setApprovedVisible((c) => c + DETAIL_LIST_STEP)}
                            >
                              Load more ({remaining} remaining)
                            </button>
                          </div>
                        )}
                      </section>
                    )
                  })()
                )}
                {tasks.some((task) => task.approval_status === 'rejected') && (
                  <p className="muted rejected-note">
                    {tasks.filter((task) => task.approval_status === 'rejected').length} rejected proposal(s) are saved and will not appear in task tracking.
                  </p>
                )}
              </>
            )}
          </section>
        </div>
      )}

      </div>
    </article>
  )
}

function EvidenceQuote({ text }) {
  return (
    <blockquote className="evidence-quote">
      <CollapsibleText text={text} lines={3} minChars={180} />
      <footer>Source: meeting transcript</footer>
    </blockquote>
  )
}

function ComparisonCard({ comparison, busy, onDecision }) {
  const chipClass = comparison.comparison_type === 'possible_conflict'
    ? 'status-chip attention-chip'
    : comparison.comparison_type === 'reaffirmation'
      ? 'status-chip'
      : 'status-chip change-chip'

  return (
    <article className="comparison-card">
      <header className="comparison-card-header">
        <h3>{comparisonLabels[comparison.comparison_type]}</h3>
        <span className={chipClass} title={comparisonLabels[comparison.comparison_type]}>
          {comparisonLabels[comparison.comparison_type]}
        </span>
      </header>
      <div className="comparison-columns">
        <ComparisonEvidence title="Earlier" evidence={comparison.earlier} />
        <ComparisonEvidence title="New" evidence={comparison.current} />
      </div>
      <div className="comparison-explanation">
        <strong>Why flagged:</strong>
        <CollapsibleText text={comparison.explanation} lines={3} minChars={180} />
      </div>
      <div className="comparison-uncertainty">
        <strong>Uncertainty:</strong>
        <CollapsibleText text={comparison.uncertainty} lines={3} minChars={180} />
      </div>
      <div className="comparison-review-actions" aria-label="Record comparison review decision">
        {[
          ['keep_earlier', 'Keep earlier'],
          ['accept_new', 'Accept new'],
          ['review_later', 'Review later'],
        ].map(([value, label]) => (
          <button
            className={comparison.review_decision === value ? 'button button-primary' : 'button button-secondary'}
            type="button"
            key={value}
            aria-pressed={comparison.review_decision === value}
            disabled={busy}
            onClick={() => onDecision(comparison.id, value)}
          >
            {label}
          </button>
        ))}
      </div>
    </article>
  )
}

function DecisionConflictCard({ finding, busy, onResolve }) {
  const canResolve = finding.resolution_status === 'unresolved'
    && ['contradicts', 'supersedes'].includes(finding.classification)
  const choiceLabels = {
    keep_old: 'Kept earlier decision',
    replace: 'Replaced earlier decision',
    mark_exception: 'Marked as an exception',
  }
  const header = (
    <header className="comparison-card-header">
      <h3>{finding.classification.replace('_', ' ')}</h3>
      <span className={canResolve ? 'status-chip attention-chip' : 'status-chip'}>
        {finding.resolution_status === 'resolved'
          ? choiceLabels[finding.resolution_choice] || 'Resolved'
          : finding.classification}
      </span>
    </header>
  )
  const content = (
    <>
      <div className="comparison-columns">
        <section className="comparison-side" aria-label="Earlier decision">
          <h4>Earlier decision</h4>
          <CollapsibleText text={finding.earlier_decision_text} lines={3} minChars={180} className="comparison-description" />
          <EvidenceQuote text={finding.earlier_source_quote} />
          <p className="comparison-source">
            {finding.earlier_speaker_name || 'Speaker not identified'}
            {finding.earlier_meeting_date ? ` · ${finding.earlier_meeting_date}` : ''}
          </p>
        </section>
        <section className="comparison-side" aria-label="New decision">
          <h4>New decision</h4>
          <CollapsibleText text={finding.new_decision_text} lines={3} minChars={180} className="comparison-description" />
          <EvidenceQuote text={finding.new_source_quote} />
          <p className="comparison-source">
            {finding.new_speaker_name || 'Speaker not identified'}
            {finding.new_meeting_date ? ` · ${finding.new_meeting_date}` : ''}
          </p>
        </section>
      </div>
      <div className="comparison-explanation">
        <strong>Reason:</strong>
        <CollapsibleText text={finding.reason} lines={3} minChars={180} />
      </div>
      <p className="comparison-uncertainty">
        Similarity: {finding.similarity.toFixed(2)} · Retrieved by {finding.retrieval_method.replace('_', ' ')}
      </p>
      {canResolve && (
        <div className="comparison-review-actions" aria-label="Resolve decision conflict">
          {CONFLICT_RESOLUTION_OPTIONS.map(({ choice, label }) => (
            <button
              className="button button-secondary"
              type="button"
              key={choice}
              disabled={busy}
              onClick={() => onResolve(finding.id, choice)}
            >
              {busy ? 'Saving…' : label}
            </button>
          ))}
        </div>
      )}
    </>
  )

  return <article className="comparison-card">{header}{content}</article>
}

function ReviewTaskCard({ task, busy, selected, onSelect, onAction, onSave, onAddToRoster }) {
  const [draft, setDraft] = useState(null)
  const [dateError, setDateError] = useState('')
  const needsDeadlineConfirmation = task.deadline_certainty === 'ambiguous' && !task.due_date

  function beginEdit() {
    if (selected) onSelect(false)
    setDateError('')
    setDraft({
      description: task.description,
      owner: task.owner || '',
      due_date: task.due_date || '',
      due_date_text: task.due_date_text || '',
    })
  }

  async function submitEdit(event) {
    event.preventDefault()
    const normalizedDate = parseCalendarDateInput(draft.due_date)
    if (normalizedDate === null) {
      setDateError('Enter a valid date as dd-mm-yyyy or yyyy-mm-dd.')
      return
    }
    setDateError('')
    const saved = await onSave(task.id, {
      description: draft.description,
      owner: draft.owner.trim() || null,
      due_date: normalizedDate || null,
      due_date_text: draft.due_date_text.trim() || null,
    })
    if (saved) setDraft(null)
  }

  return (
    <li className="analysis-item">
      {draft ? (
        <form className="task-edit-form" onSubmit={submitEdit}>
          <div className="field">
            <label htmlFor={`task-description-${task.id}`}>Action</label>
            <textarea
              id={`task-description-${task.id}`}
              value={draft.description}
              onChange={(event) => setDraft({ ...draft, description: event.target.value })}
              maxLength={1000}
              required
            />
          </div>
          <div className="task-edit-fields">
            <div className="field">
              <label htmlFor={`task-owner-${task.id}`}>Owner</label>
              <input
                id={`task-owner-${task.id}`}
                value={draft.owner}
                onChange={(event) => setDraft({ ...draft, owner: event.target.value })}
                maxLength={200}
              />
            </div>
            <div className="field">
              <label htmlFor={`task-date-${task.id}`}>Calendar date</label>
              <input
                id={`task-date-${task.id}`}
                type="text"
                inputMode="numeric"
                placeholder="dd-mm-yyyy or yyyy-mm-dd"
                value={draft.due_date}
                onChange={(event) => {
                  setDateError('')
                  setDraft({ ...draft, due_date: event.target.value })
                }}
              />
              {dateError && <p className="field-error" role="alert">{dateError}</p>}
            </div>
            <div className="field">
              <label htmlFor={`task-date-text-${task.id}`}>Original date phrase</label>
              <input
                id={`task-date-text-${task.id}`}
                value={draft.due_date_text}
                onChange={(event) => setDraft({ ...draft, due_date_text: event.target.value })}
                maxLength={200}
                placeholder="For example, by Friday"
              />
            </div>
          </div>
          <div className="form-actions">
            <button className="button button-primary" type="submit" disabled={busy}>Save changes</button>
            <button className="button button-secondary" type="button" onClick={() => setDraft(null)} disabled={busy}>Cancel</button>
          </div>
        </form>
      ) : (
        <>
          <div className="analysis-item-header">
            <label className="task-select-control">
              <input
                type="checkbox"
                checked={selected}
                onChange={(event) => onSelect(event.target.checked)}
                disabled={busy || needsDeadlineConfirmation}
              />
              <span className="sr-only">Select {task.description} for approval</span>
            </label>
            <h3>{task.description}</h3>
            <span className="status-chip">Proposed</span>
          </div>
          <div className="metadata-chips">
            <SpeakerChip
              speakerName={task.speaker_name}
              status={task.speaker_attribution_status}
            />
            {task.owner ? (
              <span className={task.owner_roster_status === 'ambiguous' ? 'metadata-chip attention-chip' : 'metadata-chip'}>
                Owner: {task.owner}
                {task.owner_roster_status === 'unmapped' && ' (not in roster)'}
                {task.owner_roster_status === 'ambiguous' && ' (ambiguous roster match)'}
              </span>
            ) : (
              <span className="metadata-chip unknown">Unassigned</span>
            )}
            {task.owner && task.owner_roster_status === 'unmapped' && (
              <button
                type="button"
                className="button button-secondary button-sm add-roster-btn"
                onClick={() => onAddToRoster && onAddToRoster(task.owner)}
                disabled={busy}
              >
                Add to roster
              </button>
            )}
            {task.deadline_text || task.due_date_text ? (
              <span className="metadata-chip">
                Phrase: {task.deadline_text || task.due_date_text}
              </span>
            ) : null}
            {task.due_date ? (
              <span className={task.deadline_certainty === 'resolved' ? 'metadata-chip resolved-date' : 'metadata-chip'}>
                {task.deadline_certainty === 'resolved' ? 'Resolved date: ' : 'Date: '}
                {formatDisplayDate(task.due_date)}
              </span>
            ) : (
              <span className="metadata-chip unknown">No resolved date</span>
            )}
            {task.deadline_certainty === 'resolved' && (
              <span className="metadata-chip resolved-date">Resolved from phrase</span>
            )}
              {task.has_unresolved_conflict && (
                <span className="status-chip attention-chip">
                  Source decision has an unresolved conflict
                </span>
              )}
            {needsDeadlineConfirmation && (
              <span className="metadata-chip ambiguous-date" role="alert">
                Ambiguous — confirm or enter a date
              </span>
            )}
          </div>
          <ReviewTaskEvidence text={task.evidence_text} />
          <p className="confidence-label">Confidence: {task.confidence}</p>
          <div className="task-review-actions">
            <button className="button button-primary" type="button" onClick={() => onAction(task, 'approve')} disabled={busy || needsDeadlineConfirmation}>
              Approve
            </button>
            <button className="button button-danger" type="button" onClick={() => onAction(task, 'reject')} disabled={busy}>
              Reject
            </button>
            <button className="button button-secondary" type="button" onClick={beginEdit} disabled={busy}>
              Edit
            </button>
            <button className="button button-danger" type="button" onClick={() => onAction(task, 'remove')} disabled={busy}>
              Remove
            </button>
          </div>
        </>
      )}
    </li>
  )
}

function ComparisonEvidence({ title, evidence }) {
  return (
    <section className="comparison-side" aria-label={`${title} commitment`}>
      <h4>{title}</h4>
      <p className="comparison-description">{evidence.description}</p>
      <EvidenceQuote text={evidence.evidence_text} />
      <p className="comparison-source">
        {evidence.meeting_title}
        {evidence.meeting_date ? ` · ${evidence.meeting_date}` : ''}
      </p>
      <div className="metadata-chips">
        <SpeakerChip
          speakerName={evidence.speaker_name}
          status={evidence.speaker_attribution_status}
        />
        <span className={evidence.owner ? 'metadata-chip' : 'metadata-chip unknown'}>
          {evidence.owner ? `Owner: ${evidence.owner}` : 'Unassigned'}
        </span>
        {evidence.item_type === 'action_item' && (
          <>
            {evidence.deadline_text || evidence.due_date_text ? (
              <span className="metadata-chip">
                Phrase: {evidence.deadline_text || evidence.due_date_text}
              </span>
            ) : null}
            {evidence.due_date ? (
              <span className="metadata-chip resolved-date">
                Date: {evidence.due_date}
                {evidence.deadline_certainty === 'resolved' ? ' · Resolved from phrase' : ''}
              </span>
            ) : (
              <span className="metadata-chip unknown">No resolved date</span>
            )}
          </>
        )}
      </div>
    </section>
  )
}

export default MeetingDetailPage
