import { useEffect, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'
import { ChevronDown, ChevronRight, Eye, EyeOff, Lock, LogIn } from 'lucide-react'
import { getAuthConfig } from '../api/auth.js'
import { useAuth } from '../auth/useAuth.js'
import {
  getLoginErrorMessage,
  getLoginRedirectTarget,
  sanitizeNextPath,
} from '../auth/routeGuards.js'

function LoginPage() {
  const { user, loading, login } = useAuth()
  const [searchParams] = useSearchParams()
  const nextPath = sanitizeNextPath(searchParams.get('next'))
  const queryError = searchParams.get('error')

  const [config, setConfig] = useState({ google_enabled: false, password_login_enabled: false })
  const [configLoading, setConfigLoading] = useState(true)
  const [configError, setConfigError] = useState('')

  const [adminOpen, setAdminOpen] = useState(false)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState('')

  useEffect(() => {
    let active = true
    async function load() {
      setConfigLoading(true)
      setConfigError('')
      try {
        const data = await getAuthConfig()
        if (active) setConfig(data)
      } catch (err) {
        if (active) setConfigError(err.message || 'Unable to load sign-in options.')
      } finally {
        if (active) setConfigLoading(false)
      }
    }
    load()
    return () => {
      active = false
    }
  }, [])

  const redirectTarget = !loading ? getLoginRedirectTarget(user, searchParams.get('next')) : null
  if (redirectTarget) {
    return <Navigate to={redirectTarget} replace />
  }

  function handleGoogleSignIn() {
    const target = `/api/auth/google/login?next=${encodeURIComponent(nextPath)}`
    window.location.assign(target)
  }

  async function handleAdminSubmit(event) {
    event.preventDefault()
    setSubmitting(true)
    setFormError('')
    try {
      await login(email.trim(), password)
    } catch (err) {
      setFormError(err.message || 'Sign in failed.')
    } finally {
      setSubmitting(false)
    }
  }

  const bannerMessage = getLoginErrorMessage(queryError)

  return (
    <div className="login-page">
      <main className="login-card" aria-labelledby="login-title">
        <div className="login-header">
          <span className="wordmark">MeetFlow</span>
          <h1 id="login-title">Sign in to workspace</h1>
          <p className="login-subtitle">
            Invite-only access for reviewing meeting decisions, tasks, and reminders.
          </p>
        </div>

        {(bannerMessage || configError) && (
          <div className="notice notice-error" role="alert">
            <p>{bannerMessage || configError}</p>
          </div>
        )}

        {configLoading ? (
          <p className="login-loading" role="status">Loading sign-in options…</p>
        ) : (
          <div className="login-actions-stack">
            {config.google_enabled && (
              <button
                type="button"
                className="button button-primary login-google-btn"
                onClick={handleGoogleSignIn}
              >
                <LogIn size={18} aria-hidden="true" />
                Sign in with Google
              </button>
            )}

            {!config.google_enabled && !config.password_login_enabled && (
              <div className="notice notice-error" role="alert">
                <p>No sign-in method is currently enabled. Contact an administrator.</p>
              </div>
            )}

            {config.password_login_enabled && (
              <div className="admin-signin-section">
                <button
                  type="button"
                  className="admin-signin-toggle"
                  aria-expanded={adminOpen}
                  onClick={() => setAdminOpen((prev) => !prev)}
                >
                  {adminOpen ? (
                    <ChevronDown size={16} aria-hidden="true" />
                  ) : (
                    <ChevronRight size={16} aria-hidden="true" />
                  )}
                  <Lock size={14} aria-hidden="true" />
                  Admin sign in
                </button>

                {adminOpen && (
                  <form className="admin-signin-form" onSubmit={handleAdminSubmit}>
                    {formError && (
                      <div className="notice notice-error" role="alert">
                        <p>{formError}</p>
                      </div>
                    )}
                    <label className="field">
                      Email
                      <input
                        type="email"
                        autoComplete="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        required
                        placeholder="admin@meetflow.local"
                      />
                    </label>
                    <label className="field">
                      Password
                      <div className="password-input-wrap">
                        <input
                          type={showPassword ? 'text' : 'password'}
                          autoComplete="current-password"
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          required
                        />
                        <button
                          type="button"
                          className="password-toggle-btn"
                          onClick={() => setShowPassword((prev) => !prev)}
                          aria-label={showPassword ? 'Hide password' : 'Show password'}
                        >
                          {showPassword ? (
                            <EyeOff size={16} aria-hidden="true" />
                          ) : (
                            <Eye size={16} aria-hidden="true" />
                          )}
                        </button>
                      </div>
                    </label>
                    <button
                      type="submit"
                      className="button button-secondary"
                      disabled={submitting}
                    >
                      {submitting ? 'Signing in…' : 'Sign in'}
                    </button>
                  </form>
                )}
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  )
}

export default LoginPage
