import { Link } from 'react-router-dom'
import { ArrowRight, Check, FileAudio, ListChecks, Sparkles } from 'lucide-react'
import { useAuth } from '../auth/useAuth.js'
import { getLandingActions } from '../auth/routeGuards.js'

const steps = [
  {
    number: '01',
    title: 'Bring the conversation',
    text: 'Add a meeting title, date, and transcript. MeetFlow keeps the source attached.',
  },
  {
    number: '02',
    title: 'Review the evidence',
    text: 'See proposed actions alongside the exact language that supports each decision.',
  },
  {
    number: '03',
    title: 'Move work forward',
    text: 'Approve, edit, and assign tasks, then sync the work that matters to Trello.',
  },
]

function LandingPage() {
  const { user } = useAuth()
  const actions = getLandingActions(user)
  const primaryAction = actions.find((item) => item.variant === 'primary') || actions[0]
  const secondaryAction = actions.find((item) => item.variant !== 'primary') || null

  return (
    <div className="landing-page">
      <nav className="landing-nav" aria-label="Primary navigation">
        <Link className="landing-brand" to="/">MeetFlow</Link>
        <div className="landing-nav-actions">
          {secondaryAction && (
            <Link className="landing-nav-link" to={secondaryAction.to}>
              {secondaryAction.label}
            </Link>
          )}
          <Link className="button button-primary landing-nav-button" to={primaryAction.to}>
            {primaryAction.label}
          </Link>
        </div>
      </nav>

      <main>
        <section className="landing-hero" aria-labelledby="landing-title">
          <div className="landing-copy">
            <p className="landing-eyebrow"><Sparkles size={15} aria-hidden="true" /> Meetings into momentum</p>
            <h1 id="landing-title">Turn conversations into clear next steps.</h1>
            <p className="landing-lead">
              MeetFlow finds decisions and proposed actions inside your meeting transcripts,
              keeps every result connected to its evidence, and helps you approve work with confidence.
            </p>
            <div className="landing-actions">
              <Link className="button button-primary" to={primaryAction.to}>
                {primaryAction.label} <ArrowRight size={18} aria-hidden="true" />
              </Link>
              {secondaryAction && (
                <Link className="landing-text-link" to={secondaryAction.to}>
                  {secondaryAction.label}
                </Link>
              )}
            </div>
          </div>

          <div className="landing-visual" aria-label="MeetFlow meeting review preview">
            <div className="landing-orbit landing-orbit-one" />
            <div className="landing-orbit landing-orbit-two" />
            <div className="meeting-preview-card landing-preview-main">
              <div className="preview-header">
                <div>
                  <span className="preview-kicker">Q4 planning</span>
                  <strong>Weekly product review</strong>
                </div>
                <span className="preview-status">Analyzed</span>
              </div>
              <div className="preview-transcript">
                <span className="preview-speaker">Maya</span>
                <p>“Let’s ship the revised onboarding by Friday and ask Sam to update the checklist.”</p>
              </div>
              <div className="preview-task">
                <span className="preview-task-check"><Check size={14} aria-hidden="true" /></span>
                <div>
                  <span>Proposed task</span>
                  <strong>Update onboarding checklist</strong>
                </div>
              </div>
            </div>

            <div className="meeting-preview-card landing-preview-float landing-preview-float-left">
              <FileAudio size={19} aria-hidden="true" />
              <div>
                <span>Transcript</span>
                <strong>Evidence linked</strong>
              </div>
            </div>
            <div className="meeting-preview-card landing-preview-float landing-preview-float-right">
              <ListChecks size={19} aria-hidden="true" />
              <div>
                <span>Approved</span>
                <strong>3 tasks ready</strong>
              </div>
            </div>
          </div>
        </section>

        <section className="landing-proof" aria-label="MeetFlow workflow">
          <p>From meeting room to action list</p>
          <div className="landing-proof-list">
            {steps.map((step) => (
              <article className="landing-step" key={step.number}>
                <span>{step.number}</span>
                <h2>{step.title}</h2>
                <p>{step.text}</p>
              </article>
            ))}
          </div>
        </section>
      </main>
    </div>
  )
}

export default LandingPage
