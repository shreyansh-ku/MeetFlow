import { useEffect, useState } from 'react'
import { Eye, EyeOff, KeyRound, RotateCcw, ShieldCheck, UserPlus, UserX } from 'lucide-react'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import {
  changePassword,
  createUser,
  deactivateUser,
  listUsers,
  reactivateUser,
} from '../api/auth.js'
import { useAuth } from '../auth/useAuth.js'

function UsersSettingsPage() {
  const { user: currentUser } = useAuth()
  const [users, setUsers] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [email, setEmail] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [role, setRole] = useState('member')
  const [password, setPassword] = useState('')
  const [showInvitePw, setShowInvitePw] = useState(false)
  const [creating, setCreating] = useState(false)
  const [busyId, setBusyId] = useState('')
  const [showInactive, setShowInactive] = useState(false)
  const [confirmReactivateId, setConfirmReactivateId] = useState('')

  const [currentPw, setCurrentPw] = useState('')
  const [newPw, setNewPw] = useState('')
  const [pwBusy, setPwBusy] = useState(false)
  const [pwMessage, setPwMessage] = useState('')
  const [pwError, setPwError] = useState('')
  const [refreshKey, setRefreshKey] = useState(0)

  function reloadUsers() {
    setLoading(true)
    setError('')
    setRefreshKey((k) => k + 1)
  }

  useEffect(() => {
    let active = true
    listUsers()
      .then((data) => {
        if (!active) return
        setUsers(data)
        setLoading(false)
      })
      .catch((err) => {
        if (!active) return
        setError(err.message || 'Could not load users.')
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [refreshKey])

  async function handleCreateUser(event) {
    event.preventDefault()
    setCreating(true)
    setError('')
    setNotice('')
    try {
      const created = await createUser({
        email: email.trim(),
        display_name: displayName.trim(),
        role,
        password,
      })
      setEmail('')
      setDisplayName('')
      setRole('member')
      setPassword('')
      setNotice(`Invited ${created.email} (${created.role}).`)
      reloadUsers()
    } catch (err) {
      setError(err.message || 'Could not create user.')
    } finally {
      setCreating(false)
    }
  }

  async function handleDeactivate(target) {
    setBusyId(target.id)
    setError('')
    setNotice('')
    try {
      await deactivateUser(target.id)
      setNotice(`Deactivated ${target.email}.`)
      reloadUsers()
    } catch (err) {
      setError(err.message || 'Could not deactivate user.')
    } finally {
      setBusyId('')
    }
  }

  async function handleReactivate(target) {
    setBusyId(target.id)
    setError('')
    setNotice('')
    try {
      await reactivateUser(target.id)
      setConfirmReactivateId('')
      setNotice(`Reactivated ${target.email}.`)
      reloadUsers()
    } catch (err) {
      setConfirmReactivateId('')
      setError(err.message || 'Could not reactivate user.')
    } finally {
      setBusyId('')
    }
  }

  async function handleChangePassword(event) {
    event.preventDefault()
    setPwBusy(true)
    setPwError('')
    setPwMessage('')
    try {
      await changePassword(currentPw, newPw)
      setCurrentPw('')
      setNewPw('')
      setPwMessage('Password updated.')
    } catch (err) {
      setPwError(err.message || 'Could not update password.')
    } finally {
      setPwBusy(false)
    }
  }

  return (
    <section className="page-section" aria-labelledby="users-page-title">
      <header className="page-header">
        <div>
          <Breadcrumb section="Settings" page="Users" />
          <h1 id="users-page-title">Users & access</h1>
          <p className="page-subtitle">
            Invite workspace members and manage administrator access.
          </p>
        </div>
      </header>

      {error && (
        <div className="notice notice-error" role="alert">
          <p>{error}</p>
        </div>
      )}
      {notice && (
        <div className="notice notice-ok" role="status">
          <p>{notice}</p>
        </div>
      )}

      <div className="settings-stack">
        <form className="settings-card people-form" onSubmit={handleCreateUser}>
          <h2>
            <UserPlus size={18} aria-hidden="true" /> Invite user
          </h2>
          <div className="people-form-row">
            <label className="field">
              Email *
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                placeholder="teammate@company.com"
              />
            </label>
            <label className="field">
              Display name *
              <input
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                required
                maxLength={120}
                placeholder="e.g. Priya Sharma"
              />
            </label>
          </div>
          <div className="people-form-row">
            <label className="field">
              Role
              <select value={role} onChange={(e) => setRole(e.target.value)}>
                <option value="member">Member (Google sign-in)</option>
                <option value="admin">Admin</option>
              </select>
            </label>
            <label className="field">
              Initial password (min 12 chars) *
              <div className="password-input-wrap">
                <input
                  type={showInvitePw ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  minLength={12}
                  maxLength={256}
                  placeholder="At least 12 characters"
                />
                <button
                  type="button"
                  className="password-toggle-btn"
                  onClick={() => setShowInvitePw((prev) => !prev)}
                  aria-label={showInvitePw ? 'Hide password' : 'Show password'}
                >
                  {showInvitePw ? <EyeOff size={16} aria-hidden="true" /> : <Eye size={16} aria-hidden="true" />}
                </button>
              </div>
            </label>
          </div>
          <div>
            <button type="submit" className="button button-primary" disabled={creating}>
              {creating ? 'Inviting…' : 'Create user'}
            </button>
          </div>
        </form>

        <section className="settings-card" aria-labelledby="users-list-heading">
          <div className="section-header-with-filter">
            <h2 id="users-list-heading">
              <ShieldCheck size={18} aria-hidden="true" /> Workspace users ({showInactive ? users.length : users.filter((u) => u.active).length})
            </h2>
            <label className="show-inactive-toggle">
              <input
                type="checkbox"
                checked={showInactive}
                onChange={(e) => {
                  setShowInactive(e.target.checked)
                  setConfirmReactivateId('')
                }}
              />
              Show inactive
            </label>
          </div>
          {loading ? (
            <LoadingSkeleton label="Loading users…" rows={3} />
          ) : (() => {
            const visibleUsers = showInactive ? users : users.filter((item) => item.active)
            const hiddenCount = users.length - visibleUsers.length
            return visibleUsers.length === 0 ? (
              <p className="empty-state">
                No active users found.{hiddenCount > 0 ? ` (${hiddenCount} inactive hidden)` : ''}
              </p>
            ) : (
              <ul className="users-list stagger-list">
                {visibleUsers.map((item) => {
                  const isSelf = item.id === currentUser?.id
                  const isConfirmingReactivate = confirmReactivateId === item.id
                  const isBusy = busyId === item.id
                  return (
                    <li key={item.id} className="user-row">
                      <div className="user-row-meta">
                        <strong>{item.name || item.display_name || item.email}</strong>
                        <span className="user-row-email">{item.email}</span>
                        <div className="user-row-chips">
                          <span className={`status-chip ${item.role === 'admin' ? 'status-approved' : 'status-proposed'}`}>
                            {item.role}
                          </span>
                          <span className="status-chip status-unknown">
                            {item.auth_provider}
                          </span>
                          {!item.active && (
                            <span className="status-chip status-conflict">Inactive</span>
                          )}
                        </div>
                      </div>
                      <div className="user-row-actions">
                        {item.active && !isSelf && (
                          <button
                            type="button"
                            className="button button-secondary button-sm"
                            disabled={isBusy}
                            onClick={() => handleDeactivate(item)}
                          >
                            <UserX size={16} aria-hidden="true" />
                            {isBusy ? 'Deactivating…' : 'Deactivate'}
                          </button>
                        )}
                        {!item.active && (
                          isConfirmingReactivate ? (
                            <div className="inline-confirm-group">
                              <button
                                type="button"
                                className="button button-primary button-sm"
                                disabled={isBusy}
                                onClick={() => handleReactivate(item)}
                              >
                                {isBusy ? 'Reactivating…' : 'Confirm reactivate'}
                              </button>
                              <button
                                type="button"
                                className="button button-secondary button-sm"
                                disabled={isBusy}
                                onClick={() => setConfirmReactivateId('')}
                              >
                                Cancel
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="button button-secondary button-sm"
                              disabled={isBusy}
                              onClick={() => setConfirmReactivateId(item.id)}
                            >
                              <RotateCcw size={16} aria-hidden="true" />
                              Reactivate
                            </button>
                          )
                        )}
                      </div>
                    </li>
                  )
                })}
              </ul>
            )
          })()}
        </section>

        {currentUser?.auth_provider === 'password' && (
          <form className="settings-card people-form" onSubmit={handleChangePassword}>
            <h2>
              <KeyRound size={18} aria-hidden="true" /> Change your password
            </h2>
            {pwError && (
              <div className="notice notice-error" role="alert">
                <p>{pwError}</p>
              </div>
            )}
            {pwMessage && (
              <div className="notice notice-ok" role="status">
                <p>{pwMessage}</p>
              </div>
            )}
            <div className="people-form-row">
              <label className="field">
                Current password
                <input
                  type="password"
                  value={currentPw}
                  onChange={(e) => setCurrentPw(e.target.value)}
                  required
                />
              </label>
              <label className="field">
                New password (min 12 chars)
                <input
                  type="password"
                  value={newPw}
                  onChange={(e) => setNewPw(e.target.value)}
                  required
                  minLength={12}
                  maxLength={256}
                />
              </label>
            </div>
            <div>
              <button type="submit" className="button button-secondary" disabled={pwBusy}>
                {pwBusy ? 'Updating…' : 'Update password'}
              </button>
            </div>
          </form>
        )}
      </div>
    </section>
  )
}

export default UsersSettingsPage
