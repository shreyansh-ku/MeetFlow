import { useEffect, useState } from 'react'
import { getSlackSettings, testSlackSettings } from '../api/slack.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'

function SlackSettingsPage() {
  const [status, setStatus] = useState(null)
  const [loading, setLoading] = useState(true)
  const [testing, setTesting] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    let active = true
    getSlackSettings()
      .then((result) => {
        if (active) {
          setStatus(result)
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
  }, [])

  async function handleTest() {
    setTesting(true)
    setError('')
    setNotice('')
    try {
      const result = await testSlackSettings()
      setNotice(`Test message succeeded via ${result.channel === 'slack_dm' ? 'Slack bot auth' : 'Slack webhook'}.`)
    } catch (reason) {
      setError(reason.message)
    } finally {
      setTesting(false)
    }
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <Breadcrumb section="Settings" page="Slack" />
          <h1>Slack settings</h1>
          <p className="page-description">
            Optional Slack delivery for deadline reminders and confirmed weekly digests. Credentials stay in backend environment variables.
          </p>
        </div>
      </header>

      {error && <div className="notice notice-error" role="alert"><p>{error}</p></div>}
      {notice && <div className="notice" role="status"><p>{notice}</p></div>}

      {loading ? (
        <LoadingSkeleton label="Checking Slack configuration…" rows={2} />
      ) : status ? (
        <div className="settings-grid">
          <section className="settings-card" aria-labelledby="slack-status-heading">
            <h2 id="slack-status-heading">Configuration status</h2>
            <p>
              <span
                className={`status-dot ${status.configured ? 'status-dot-success' : ''}`}
                aria-hidden="true"
              />
              {status.configured ? 'Configured' : 'Not configured (in-app only)'}
            </p>
            <p className="muted">
              Incoming webhook: {status.webhook_configured ? 'Configured' : 'Not configured'}
            </p>
            <p className="muted">
              Bot token (DMs): {status.bot_configured ? 'Configured' : 'Not configured'}
            </p>
          </section>

          <section className="settings-card" aria-labelledby="slack-test-heading">
            <h2 id="slack-test-heading">Verify delivery</h2>
            <p className="muted">
              Send a test message to verify backend Slack connectivity without exposing credentials.
            </p>
            <button
              className="button button-primary"
              type="button"
              onClick={handleTest}
              disabled={!status.configured || testing}
            >
              {testing ? 'Sending…' : 'Send test message'}
            </button>
          </section>
        </div>
      ) : null}
    </section>
  )
}

export default SlackSettingsPage
