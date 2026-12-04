import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { analyzeMeeting, createMeeting } from '../api/meetings.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'

const sampleTranscript = `Priya: We should review the launch checklist before Friday.
Rahul: I will share the frontend update by Friday.
Mina: I can send the customer email draft after the review.`

function NewMeetingPage() {
  const navigate = useNavigate()
  const [title, setTitle] = useState('')
  const [meetingDate, setMeetingDate] = useState('')
  const [projectId, setProjectId] = useState('')
  const [transcript, setTranscript] = useState('')
  const [touched, setTouched] = useState({})
  const [submitted, setSubmitted] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  const errors = {
    title: title.trim() ? '' : 'Add a meeting title.',
    transcript: transcript.trim() ? '' : 'Add a transcript to continue.',
  }
  const wordCount = transcript.trim() ? transcript.trim().split(/\s+/).length : 0

  async function handleSubmit(event) {
    event.preventDefault()
    setSubmitted(true)
    setTouched({ title: true, transcript: true })
    if (errors.title || errors.transcript) return

    setSaving(true)
    setError('')
    try {
      const meeting = await createMeeting({
        title: title.trim(),
        meeting_date: meetingDate || null,
        project_id: projectId.trim() || null,
        transcript: transcript.trim(),
      })
      try {
        await analyzeMeeting(meeting.id)
        navigate(`/meetings/${meeting.id}`)
      } catch (analysisError) {
        navigate(`/meetings/${meeting.id}`, {
          state: { analysisError: analysisError.message },
        })
      }
    } catch (reason) {
      setError(reason.message)
    } finally {
      setSaving(false)
    }
  }

  function showError(field) {
    return (touched[field] || submitted) && errors[field]
  }

  return (
    <section className="form-page">
      <header className="page-header">
        <div>
          <Breadcrumb section="Workspace" page="New meeting" />
          <h1>New meeting</h1>
          <p className="page-description">Save a transcript to prepare it for review.</p>
        </div>
      </header>

      <form className="meeting-form" onSubmit={handleSubmit} noValidate aria-busy={saving}>
        <div className="field">
          <label htmlFor="meeting-title">Title <span aria-hidden="true">*</span></label>
          <input
            id="meeting-title"
            autoComplete="off"
            maxLength={200}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, title: true }))}
            aria-invalid={Boolean(showError('title'))}
            aria-describedby={showError('title') ? 'title-error' : undefined}
          />
          {showError('title') && <p className="field-error" id="title-error">{errors.title}</p>}
        </div>

        <div className="field">
          <label htmlFor="meeting-date">Date</label>
          <input
            id="meeting-date"
            type="date"
            value={meetingDate}
            onChange={(event) => setMeetingDate(event.target.value)}
          />
          <p className="field-help">Leave empty if unknown.</p>
        </div>

        <div className="field">
          <label htmlFor="meeting-project">Project (optional)</label>
          <input
            id="meeting-project"
            autoComplete="off"
            maxLength={200}
            value={projectId}
            onChange={(event) => setProjectId(event.target.value)}
            placeholder="Project name or ID"
          />
          <p className="field-help">Related-decision retrieval uses this project scope.</p>
        </div>

        <div className="field">
          <div className="label-row">
            <label htmlFor="meeting-transcript">Transcript <span aria-hidden="true">*</span></label>
            <button
              className="button button-secondary sample-link"
              onClick={() => setTranscript(sampleTranscript)}
              type="button"
            >
              Use sample transcript
            </button>
          </div>
          <textarea
            id="meeting-transcript"
            rows={14}
            value={transcript}
            onChange={(event) => setTranscript(event.target.value)}
            onBlur={() => setTouched((current) => ({ ...current, transcript: true }))}
            aria-invalid={Boolean(showError('transcript'))}
            aria-describedby={showError('transcript') ? 'transcript-error transcript-help' : 'transcript-help'}
          />
          {showError('transcript') && (
            <p className="field-error" id="transcript-error">{errors.transcript}</p>
          )}
          <p className="field-help" id="transcript-help">
            Paste speaker-labelled text if available. Timestamps are optional. {wordCount} words.
            {' '}Long transcripts are processed in sections.
          </p>
        </div>

        {error && <p className="notice notice-error" role="alert">Meeting could not be saved: {error}</p>}
        {saving && (
          <p className="progress-note" role="status" aria-live="polite">
            Saving the meeting and extracting its analysis. The saved transcript is unchanged.
          </p>
        )}

        <div className="form-actions">
          <button className="button button-primary" type="submit" disabled={saving}>
            {saving ? 'Extracting decisions and actions…' : 'Extract decisions and actions'}
          </button>
          <Link className="button button-secondary" to="/meetings">Cancel</Link>
        </div>
      </form>
    </section>
  )
}

export default NewMeetingPage
