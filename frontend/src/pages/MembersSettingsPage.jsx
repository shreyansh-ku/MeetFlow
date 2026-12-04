import { useEffect, useState } from 'react'
import { Mail, RotateCcw, Trash2, UserPlus, UserX, Users } from 'lucide-react'
import {
  createWorkspaceInvite,
  deactivateWorkspaceMember,
  listWorkspaceMembers,
  reactivateWorkspaceMember,
  removeWorkspaceMember,
  revokeWorkspaceInvite,
  updateWorkspaceMemberRole,
} from '../api/workspaces.js'
import { useAuth } from '../auth/useAuth.js'
import { useWorkspace } from '../auth/useWorkspace.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'

const ROLE_OPTIONS = [
  { value: 'member', label: 'Member' },
  { value: 'admin', label: 'Admin' },
  { value: 'owner', label: 'Owner' },
]

function MembersSettingsPage() {
  const { user: currentUser } = useAuth()
  const { activeWorkspace, isWorkspaceAdmin, refreshWorkspaces } = useWorkspace()
  const [members, setMembers] = useState([])
  const [invites, setInvites] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  const [inviteEmail, setInviteEmail] = useState('')
  const [inviteRole, setInviteRole] = useState('member')
  const [inviting, setInviting] = useState(false)
  const [busyId, setBusyId] = useState('')
  const [confirmRemoveId, setConfirmRemoveId] = useState('')
  const [confirmReactivateId, setConfirmReactivateId] = useState('')
  const [showInactive, setShowInactive] = useState(false)
  const [refreshKey, setRefreshKey] = useState(0)

  const workspaceId = activeWorkspace?.id || ''

  function reloadMembers() {
    setLoading(true)
    setError('')
    setRefreshKey((k) => k + 1)
  }

  useEffect(() => {
    if (!workspaceId) return
    let active = true
    listWorkspaceMembers(workspaceId, showInactive)
      .then((data) => {
        if (!active) return
        setMembers(data.members || [])
        setInvites(data.invites || [])
        setLoading(false)
      })
      .catch((err) => {
        if (!active) return
        setError(err?.message || 'Could not load workspace members.')
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [workspaceId, refreshKey, showInactive])

  async function handleInviteSubmit(event) {
    event.preventDefault()
    if (!workspaceId) return
    setInviting(true)
    setError('')
    setNotice('')
    try {
      const invite = await createWorkspaceInvite(
        workspaceId,
        inviteEmail.trim(),
        inviteRole,
      )
      setInviteEmail('')
      setInviteRole('member')
      setNotice(`Invited ${invite.email} as ${invite.role}.`)
      reloadMembers()
    } catch (err) {
      setError(err?.message || 'Could not send invite.')
    } finally {
      setInviting(false)
    }
  }

  async function handleRoleChange(member, nextRole) {
    if (!workspaceId || nextRole === member.role) return
    setBusyId(member.user_id)
    setError('')
    setNotice('')
    try {
      await updateWorkspaceMemberRole(workspaceId, member.user_id, nextRole)
      setNotice(`Updated ${member.display_name} to ${nextRole}.`)
      reloadMembers()
      if (member.user_id === currentUser?.id) {
        await refreshWorkspaces()
      }
    } catch (err) {
      setError(err?.message || 'Could not update member role.')
    } finally {
      setBusyId('')
    }
  }

  async function handleRemoveMember(member) {
    if (!workspaceId) return
    setBusyId(member.user_id)
    setError('')
    setNotice('')
    try {
      await removeWorkspaceMember(workspaceId, member.user_id)
      setConfirmRemoveId('')
      setNotice(`Removed ${member.display_name} from ${activeWorkspace.name}.`)
      reloadMembers()
      if (member.user_id === currentUser?.id) {
        await refreshWorkspaces()
      }
    } catch (err) {
      setConfirmRemoveId('')
      setError(err?.message || 'Could not remove member.')
    } finally {
      setBusyId('')
    }
  }

  async function handleDeactivateMember(member) {
    if (!workspaceId) return
    setBusyId(member.user_id)
    setError('')
    setNotice('')
    try {
      await deactivateWorkspaceMember(workspaceId, member.user_id)
      setNotice(`Deactivated ${member.display_name} in ${activeWorkspace.name}.`)
      reloadMembers()
    } catch (err) {
      setError(err?.message || 'Could not deactivate member.')
    } finally {
      setBusyId('')
    }
  }

  async function handleReactivateMember(member) {
    if (!workspaceId) return
    setBusyId(member.user_id)
    setError('')
    setNotice('')
    try {
      await reactivateWorkspaceMember(workspaceId, member.user_id)
      setConfirmReactivateId('')
      setNotice(`Reactivated ${member.display_name} in ${activeWorkspace.name}.`)
      reloadMembers()
    } catch (err) {
      setConfirmReactivateId('')
      setError(err?.message || 'Could not reactivate member.')
    } finally {
      setBusyId('')
    }
  }

  async function handleReinvite(invite) {
    if (!workspaceId) return
    setBusyId(invite.id)
    setError('')
    setNotice('')
    try {
      const recreated = await createWorkspaceInvite(workspaceId, invite.email, invite.role)
      setNotice(`Re-invited ${recreated.email} as ${recreated.role}.`)
      reloadMembers()
    } catch (err) {
      setError(err?.message || 'Could not re-invite user.')
    } finally {
      setBusyId('')
    }
  }

  async function handleRevokeInvite(invite) {
    if (!workspaceId) return
    setBusyId(invite.id)
    setError('')
    setNotice('')
    try {
      await revokeWorkspaceInvite(workspaceId, invite.id)
      setNotice(`Revoked invite for ${invite.email}.`)
      reloadMembers()
    } catch (err) {
      setError(err?.message || 'Could not revoke invite.')
    } finally {
      setBusyId('')
    }
  }

  return (
    <section className="page-section" aria-labelledby="members-page-title">
      <header className="page-header">
        <div>
          <Breadcrumb section="Settings" page="Members" />
          <h1 id="members-page-title">Workspace members</h1>
          <p className="page-description">
            Manage who can access {activeWorkspace?.name || 'this workspace'} and what permissions they hold.
          </p>
        </div>
      </header>

      {!isWorkspaceAdmin && (
        <div className="notice" role="status">
          <p>Read-only view. Only workspace owners and admins can invite, change roles, or remove members.</p>
        </div>
      )}

      {error && (
        <div className="notice notice-error" role="alert">
          <p>{error}</p>
        </div>
      )}
      {notice && (
        <div className="notice notice-ok toast-enter" role="status">
          <p>{notice}</p>
        </div>
      )}

      <div className="settings-stack">
        {isWorkspaceAdmin && (
          <form className="settings-card people-form" onSubmit={handleInviteSubmit}>
            <h2>
              <UserPlus size={18} aria-hidden="true" /> Invite member by email
            </h2>
            <div className="people-form-row">
              <label className="field">
                Email address *
                <input
                  type="email"
                  value={inviteEmail}
                  onChange={(e) => setInviteEmail(e.target.value)}
                  required
                  placeholder="teammate@company.com"
                />
              </label>
              <label className="field">
                Workspace role
                <select value={inviteRole} onChange={(e) => setInviteRole(e.target.value)}>
                  {ROLE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div>
              <button
                type="submit"
                className="button button-primary"
                disabled={inviting || !inviteEmail.trim()}
              >
                {inviting ? 'Sending invite…' : 'Send invite'}
              </button>
            </div>
          </form>
        )}

        <section className="settings-card" aria-labelledby="members-list-heading">
          <div className="section-header-with-filter">
            <h2 id="members-list-heading">
              <Users size={18} aria-hidden="true" /> Members ({showInactive ? members.length : members.filter((m) => m.status !== 'deactivated').length})
            </h2>
            <label className="show-inactive-toggle">
              <input
                type="checkbox"
                checked={showInactive}
                onChange={(e) => {
                  setLoading(true)
                  setShowInactive(e.target.checked)
                  setConfirmReactivateId('')
                  setConfirmRemoveId('')
                }}
              />
              Show inactive
            </label>
          </div>
          {loading ? (
            <div className="skeleton-stack" role="status" aria-label="Loading workspace members">
              <div className="skeleton-card skeleton-row" />
              <div className="skeleton-card skeleton-row" />
              <div className="skeleton-card skeleton-row" />
            </div>
          ) : (() => {
            const visibleMembers = showInactive
              ? members
              : members.filter((m) => m.status !== 'deactivated' && m.active)
            return visibleMembers.length === 0 ? (
              <p className="muted">No active members in this workspace.</p>
            ) : (
              <ul className="users-list stagger-list">
                {visibleMembers.map((member) => {
                  const isConfirmingRemove = confirmRemoveId === member.user_id
                  const isConfirmingReactivate = confirmReactivateId === member.user_id
                  const isDeactivated = member.status === 'deactivated' || !member.active
                  const isBusy = busyId === member.user_id
                  const isSelf = member.user_id === currentUser?.id
                  return (
                    <li key={member.user_id} className="user-row">
                      <div className="user-row-meta">
                        <strong>
                          {member.display_name}
                          {isSelf ? ' (you)' : ''}
                        </strong>
                        <span className="user-row-email">{member.email}</span>
                        <div className="user-row-chips">
                          <span
                            className={`status-chip ${
                              member.role === 'owner' || member.role === 'admin'
                                ? 'status-approved'
                                : 'status-proposed'
                            }`}
                          >
                            {member.role}
                          </span>
                          {isDeactivated && (
                            <span className="status-chip status-conflict">Inactive</span>
                          )}
                        </div>
                      </div>

                      {isWorkspaceAdmin && (
                        <div className="member-row-actions">
                          <label className="sr-only" htmlFor={`role-${member.user_id}`}>
                            Role for {member.display_name}
                          </label>
                          <select
                            id={`role-${member.user_id}`}
                            className="member-role-select"
                            value={member.role}
                            disabled={isBusy}
                            onChange={(e) => handleRoleChange(member, e.target.value)}
                          >
                            {ROLE_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>
                                {opt.label}
                              </option>
                            ))}
                          </select>

                          {member.status === 'deactivated' ? (
                            isConfirmingReactivate ? (
                              <div className="inline-confirm-group">
                                <button
                                  type="button"
                                  className="button button-primary button-sm"
                                  disabled={isBusy}
                                  onClick={() => handleReactivateMember(member)}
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
                                onClick={() => setConfirmReactivateId(member.user_id)}
                              >
                                <RotateCcw size={16} aria-hidden="true" />
                                Reactivate
                              </button>
                            )
                          ) : (
                            !isSelf && (
                              <button
                                type="button"
                                className="button button-secondary button-sm"
                                disabled={isBusy}
                                onClick={() => handleDeactivateMember(member)}
                              >
                                <UserX size={16} aria-hidden="true" />
                                Deactivate
                              </button>
                            )
                          )}

                          {isConfirmingRemove ? (
                            <div className="inline-confirm-group">
                              <button
                                type="button"
                                className="button button-danger button-sm"
                                disabled={isBusy}
                                onClick={() => handleRemoveMember(member)}
                              >
                                {isBusy ? 'Removing…' : 'Confirm remove'}
                              </button>
                              <button
                                type="button"
                                className="button button-secondary button-sm"
                                disabled={isBusy}
                                onClick={() => setConfirmRemoveId('')}
                              >
                                Cancel
                              </button>
                            </div>
                          ) : (
                            <button
                              type="button"
                              className="button button-danger button-sm member-remove-btn"
                              disabled={isBusy}
                              onClick={() => setConfirmRemoveId(member.user_id)}
                            >
                              <Trash2 size={16} aria-hidden="true" />
                              Remove
                            </button>
                          )}
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            )
          })()}
        </section>

        <section className="settings-card" aria-labelledby="pending-invites-heading">
          <h2 id="pending-invites-heading">
            <Mail size={18} aria-hidden="true" /> {showInactive ? `Invites (${invites.length})` : `Pending invites (${invites.length})`}
          </h2>
          {loading ? (
            <div className="skeleton-stack" aria-hidden="true">
              <div className="skeleton-card skeleton-row" />
            </div>
          ) : invites.length === 0 ? (
            <p className="muted">No invitations matching this view.</p>
          ) : (
            <ul className="users-list stagger-list">
              {invites.map((invite) => (
                <li key={invite.id} className="user-row">
                  <div className="user-row-meta">
                    <strong>{invite.email}</strong>
                    <div className="user-row-chips">
                      <span className="status-chip status-proposed">{invite.role}</span>
                      <span className={`status-chip ${invite.status === 'revoked' ? 'status-conflict' : ''}`}>
                        {invite.status === 'revoked' ? 'Inactive (revoked)' : invite.status}
                      </span>
                    </div>
                  </div>
                  {isWorkspaceAdmin && invite.status === 'pending' && (
                    <button
                      type="button"
                      className="button button-secondary button-sm"
                      disabled={busyId === invite.id}
                      onClick={() => handleRevokeInvite(invite)}
                    >
                      {busyId === invite.id ? 'Revoking…' : 'Revoke'}
                    </button>
                  )}
                  {isWorkspaceAdmin && invite.status === 'revoked' && (
                    <button
                      type="button"
                      className="button button-secondary button-sm"
                      disabled={busyId === invite.id}
                      onClick={() => handleReinvite(invite)}
                    >
                      <RotateCcw size={16} aria-hidden="true" />
                      {busyId === invite.id ? 'Inviting…' : 'Re-invite'}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </section>
  )
}

export default MembersSettingsPage
