import { useEffect, useState } from 'react'
import { useWorkspace } from '../auth/useWorkspace.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'
import {
  createPerson,
  deactivatePerson,
  getPersonSuggestions,
  listPeople,
  reactivatePerson,
  updatePerson,
} from '../api/people.js'

const COMMON_TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Asia/Kolkata',
  'Asia/Tokyo',
  'Asia/Singapore',
  'Australia/Sydney',
]

function PersonForm({ initialData, onSave, onCancel, busy, error }) {
  const isEditing = Boolean(initialData?.id)
  const [displayName, setDisplayName] = useState(initialData?.display_name || '')
  const [aliasesText, setAliasesText] = useState((initialData?.aliases || []).join(', '))
  const [email, setEmail] = useState(initialData?.email || '')
  const [timezone, setTimezone] = useState(initialData?.timezone || '')
  const [trelloMemberId, setTrelloMemberId] = useState(initialData?.trello_member_id || '')
  const [slackUserId, setSlackUserId] = useState(initialData?.slack_user_id || '')

  function handleSubmit(event) {
    event.preventDefault()
    const aliases = aliasesText
      .split(',')
      .map((a) => a.trim())
      .filter(Boolean)

    onSave({
      display_name: displayName.trim(),
      aliases,
      email: email.trim() || null,
      timezone: timezone.trim() || null,
      trello_member_id: trelloMemberId.trim() || null,
      slack_user_id: slackUserId.trim() || null,
    })
  }

  return (
    <form className="settings-card people-form" onSubmit={handleSubmit}>
      <h2>{isEditing ? `Edit ${initialData.display_name}` : 'Add team member'}</h2>
      {error && (
        <div className="notice notice-error" role="alert">
          <p>{error}</p>
        </div>
      )}

      <label className="field">
        Display name *
        <input
          type="text"
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          required
          maxLength={100}
          placeholder="e.g. Vikram Patel"
        />
      </label>

      <label className="field">
        Aliases (comma-separated)
        <input
          type="text"
          value={aliasesText}
          onChange={(e) => setAliasesText(e.target.value)}
          maxLength={200}
          placeholder="e.g. Vik, Vicky"
        />
        <span className="field-hint">Exact case-insensitive match maps to this person.</span>
      </label>

      <label className="field">
        Email
        <input
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          maxLength={150}
          placeholder="vikram@example.com"
        />
      </label>

      <label className="field">
        Timezone (IANA)
        <input
          type="text"
          list="timezones-list"
          value={timezone}
          onChange={(e) => setTimezone(e.target.value)}
          maxLength={60}
          placeholder="e.g. America/New_York"
        />
        <datalist id="timezones-list">
          {COMMON_TIMEZONES.map((tz) => (
            <option key={tz} value={tz} />
          ))}
        </datalist>
      </label>

      <div className="people-form-row">
        <label className="field">
          Trello member ID
          <input
            type="text"
            value={trelloMemberId}
            onChange={(e) => setTrelloMemberId(e.target.value)}
            maxLength={100}
            placeholder="e.g. 5e1a2b3c..."
          />
        </label>

        <label className="field">
          Slack user ID
          <input
            type="text"
            value={slackUserId}
            onChange={(e) => setSlackUserId(e.target.value)}
            maxLength={50}
            placeholder="e.g. U12345678"
          />
        </label>
      </div>

      <div className="form-actions">
        <button className="button button-primary" type="submit" disabled={busy || !displayName.trim()}>
          {busy ? 'Saving…' : isEditing ? 'Save changes' : 'Add person'}
        </button>
        {isEditing && (
          <button className="button button-secondary" type="button" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </div>
    </form>
  )
}

function PeopleSettingsPage() {
  const { isWorkspaceAdmin } = useWorkspace()
  const [people, setPeople] = useState([])
  const [suggestions, setSuggestions] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [formError, setFormError] = useState('')
  const [saving, setSaving] = useState(false)
  const [editingPerson, setEditingPerson] = useState(null)
  const [showInactive, setShowInactive] = useState(false)
  const [confirmReactivateId, setConfirmReactivateId] = useState('')
  const [announcement, setAnnouncement] = useState('')

  const [refreshKey, setRefreshKey] = useState(0)

  function loadData() {
    setLoading(true)
    setError('')
    setRefreshKey((k) => k + 1)
  }

  useEffect(() => {
    let active = true
    Promise.all([
      listPeople(false),
      getPersonSuggestions().catch(() => []),
    ])
      .then(([peopleList, suggestionList]) => {
        if (!active) return
        setPeople(peopleList)
        setSuggestions(suggestionList)
        setLoading(false)
      })
      .catch((reason) => {
        if (!active) return
        setError(reason.message)
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [refreshKey])

  async function handleCreate(payload) {
    setSaving(true)
    setFormError('')
    try {
      const created = await createPerson(payload)
      setAnnouncement(`Added ${created.display_name} to roster.`)
      setEditingPerson(null)
      await loadData()
    } catch (reason) {
      setFormError(reason.message)
    } finally {
      setSaving(false)
    }
  }

  async function handleUpdate(payload) {
    if (!editingPerson) return
    setSaving(true)
    setFormError('')
    try {
      const updated = await updatePerson(editingPerson.id, payload)
      setAnnouncement(`Updated ${updated.display_name}.`)
      setEditingPerson(null)
      await loadData()
    } catch (reason) {
      setFormError(reason.message)
    } finally {
      setSaving(false)
    }
  }

  async function handleDeactivate(person) {
    setSaving(true)
    setError('')
    try {
      await deactivatePerson(person.id)
      setAnnouncement(`Deactivated ${person.display_name}.`)
      setConfirmReactivateId('')
      await loadData()
    } catch (reason) {
      setError(reason.message)
    } finally {
      setSaving(false)
    }
  }

  async function handleReactivate(person) {
    setSaving(true)
    setError('')
    try {
      await reactivatePerson(person.id)
      setConfirmReactivateId('')
      setAnnouncement(`Reactivated ${person.display_name}.`)
      await loadData()
    } catch (reason) {
      setConfirmReactivateId('')
      setError(reason.message || 'Could not reactivate person.')
    } finally {
      setSaving(false)
    }
  }

  function handleQuickAddSuggestion(name) {
    setEditingPerson({
      display_name: name,
      aliases: [],
    })
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  return (
    <section className="people-page" aria-labelledby="people-heading">
      <header className="page-header">
        <div>
          <Breadcrumb section="Settings" page="People" />
          <h1 id="people-heading">People roster</h1>
          <p className="page-description">
            Team roster for owner attribution. Owners and speakers map strictly by display name or alias.
          </p>
        </div>
        <button className="button button-secondary" type="button" onClick={loadData} disabled={loading}>
          {loading ? 'Refreshing…' : 'Refresh'}
        </button>
      </header>

      {!isWorkspaceAdmin && (
        <div className="notice" role="status">
          <p>Read-only view. Only workspace owners and admins can add, edit, or deactivate roster members.</p>
        </div>
      )}
      {error && (
        <div className="notice notice-error" role="alert">
          <p>{error}</p>
        </div>
      )}
      <p className="sr-only" role="status" aria-live="polite">
        {announcement}
      </p>

      {isWorkspaceAdmin && suggestions.length > 0 && (
        <section className="settings-card suggestions-card" aria-labelledby="suggestions-heading">
          <h2 id="suggestions-heading">Suggested people from meetings</h2>
          <p className="muted">These names were found in meetings but are not yet in the roster:</p>
          <div className="suggestions-list">
            {suggestions.map((sug) => (
              <div key={sug.name} className="suggestion-item">
                <span className="suggestion-name">{sug.name}</span>
                <span className="suggestion-count">
                  {sug.source_count} mention{sug.source_count === 1 ? '' : 's'}
                </span>
                <button
                  type="button"
                  className="button button-secondary button-sm"
                  onClick={() => handleQuickAddSuggestion(sug.name)}
                >
                  Add to roster
                </button>
              </div>
            ))}
          </div>
        </section>
      )}

      <div className="settings-grid people-settings-grid">
        {isWorkspaceAdmin && (
          <PersonForm
            key={editingPerson?.id || 'new'}
            initialData={editingPerson}
            onSave={editingPerson?.id ? handleUpdate : handleCreate}
            onCancel={() => setEditingPerson(null)}
            busy={saving}
            error={formError}
          />
        )}

        <section className="settings-card roster-card" aria-labelledby="roster-heading">
          <div className="panel-header-row">
            <h2 id="roster-heading">
              Roster members ({showInactive ? people.length : people.filter((p) => p.active).length})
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
            <LoadingSkeleton label="Loading roster…" rows={3} />
          ) : (() => {
            const visiblePeople = showInactive ? people : people.filter((p) => p.active)
            const hiddenCount = people.length - visiblePeople.length
            if (visiblePeople.length === 0) {
              return (
                <p className="muted">
                  No active people in the roster yet.{hiddenCount > 0 ? ` (${hiddenCount} inactive hidden)` : ''}
                </p>
              )
            }
            return (
            <ul className="people-roster-list stagger-list">
              {visiblePeople.map((person) => {
                const isConfirmingReactivate = confirmReactivateId === person.id
                return (
                <li key={person.id} className={person.active ? 'people-item' : 'people-item inactive'}>
                  <div className="people-item-header">
                    <div>
                      <span className="people-name">{person.display_name}</span>
                      <span className={person.active ? 'status-chip ok-chip' : 'status-chip status-conflict'}>
                        {person.active ? 'Active' : 'Inactive'}
                      </span>
                    </div>
                    {isWorkspaceAdmin && (
                      <div className="people-item-actions">
                        <button
                          type="button"
                          className="button button-secondary button-sm"
                          onClick={() => setEditingPerson(person)}
                          disabled={saving}
                        >
                          Edit
                        </button>
                        {person.active ? (
                          <button
                            type="button"
                            className="button button-secondary button-sm"
                            onClick={() => handleDeactivate(person)}
                            disabled={saving}
                          >
                            Deactivate
                          </button>
                        ) : isConfirmingReactivate ? (
                          <div className="inline-confirm-actions">
                            <button
                              type="button"
                              className="button button-primary button-sm"
                              onClick={() => handleReactivate(person)}
                              disabled={saving}
                            >
                              {saving ? 'Reactivating…' : 'Confirm reactivate'}
                            </button>
                            <button
                              type="button"
                              className="button button-secondary button-sm"
                              onClick={() => setConfirmReactivateId('')}
                              disabled={saving}
                            >
                              Cancel
                            </button>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="button button-secondary button-sm"
                            onClick={() => setConfirmReactivateId(person.id)}
                            disabled={saving}
                          >
                            Reactivate
                          </button>
                        )}
                      </div>
                    )}
                  </div>

                  {person.aliases.length > 0 && (
                    <div className="people-aliases">
                      {person.aliases.map((alias) => (
                        <span key={alias} className="metadata-chip">
                          Alias: {alias}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="people-details muted">
                    {person.email && <span>{person.email}</span>}
                    {person.timezone && <span>{person.timezone}</span>}
                    {person.trello_member_id && <span>Trello: {person.trello_member_id}</span>}
                    {person.slack_user_id && <span>Slack: {person.slack_user_id}</span>}
                  </div>
                </li>
                )
              })}
            </ul>
            )
          })()}
        </section>
      </div>
    </section>
  )
}

export default PeopleSettingsPage
