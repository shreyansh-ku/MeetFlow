import { useEffect, useMemo, useState } from 'react'
import { discoverTrello, saveTrelloDestination } from '../api/trello.js'
import { Breadcrumb } from '../components/Breadcrumb.jsx'
import { LoadingSkeleton } from '../components/SkeletonBlock.jsx'

function TrelloSettingsPage() {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [announcement, setAnnouncement] = useState('')
  const [workspaceId, setWorkspaceId] = useState('')
  const [boardId, setBoardId] = useState('')
  const [listId, setListId] = useState('')

  async function loadDiscovery() {
    setLoading(true)
    setError('')
    try {
      const result = await discoverTrello()
      setData(result)
      const configured = result.configured
      if (configured) {
        setWorkspaceId(configured.workspace_id || (result.personal_boards.length ? '__personal__' : ''))
        setBoardId(configured.board_id || '')
        setListId(configured.list_id || '')
      } else {
        setWorkspaceId('')
        setBoardId('')
        setListId('')
      }
    } catch (reason) {
      setError(reason.message)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    let active = true
    discoverTrello()
      .then((result) => {
        if (!active) return
        setData(result)
        const configured = result.configured
        if (configured) {
          setWorkspaceId(configured.workspace_id || (result.personal_boards.length ? '__personal__' : ''))
          setBoardId(configured.board_id || '')
          setListId(configured.list_id || '')
        }
        setLoading(false)
      })
      .catch((reason) => {
        if (!active) return
        setError(reason.message)
        setLoading(false)
      })
    return () => { active = false }
  }, [])

  const workspaceOptions = useMemo(() => {
    if (!data) return []
    const workspaces = data.workspaces.map((workspace) => ({
      id: workspace.id,
      name: workspace.name,
      boards: workspace.boards,
    }))
    if (data.personal_boards.length > 0) {
      workspaces.push({
        id: '__personal__',
        name: 'Personal boards (no Workspace)',
        boards: data.personal_boards,
      })
    }
    return workspaces
  }, [data])

  const selectedWorkspace = workspaceOptions.find((item) => item.id === workspaceId)
  const boards = selectedWorkspace?.boards || []
  const selectedBoard = boards.find((item) => item.id === boardId)
  const lists = selectedBoard?.lists || []

  function handleWorkspaceChange(value) {
    setWorkspaceId(value)
    setBoardId('')
    setListId('')
  }

  function handleBoardChange(value) {
    setBoardId(value)
    setListId('')
  }

  async function handleSave(event) {
    event.preventDefault()
    setSaving(true)
    setError('')
    setAnnouncement('')
    try {
      const configured = await saveTrelloDestination({
        workspace_id: workspaceId && workspaceId !== '__personal__' ? workspaceId : null,
        board_id: boardId,
        list_id: listId,
      })
      setAnnouncement(
        `Saved ${configured.workspace_name || 'Personal board'} → ${configured.board_name} → ${configured.list_name}.`,
      )
      await loadDiscovery()
    } catch (reason) {
      setError(reason.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <Breadcrumb section="Settings" page="Trello" />
          <h1>Trello settings</h1>
          <p className="page-description">
            Choose the Trello destination used after an approved task is synced.
          </p>
        </div>
        <button className="button button-secondary" type="button" onClick={loadDiscovery} disabled={loading}>
          {loading ? 'Refreshing…' : 'Refresh'}
        </button>
      </header>

      {error && <div className="notice notice-error" role="alert"><p>{error}</p></div>}
      <p className="sr-only" role="status" aria-live="polite">{announcement}</p>

      {loading ? (
        <LoadingSkeleton label="Connecting to Trello…" rows={2} />
      ) : data ? (
        <div className="settings-grid">
          <section className="settings-card" aria-labelledby="connection-heading">
            <h2 id="connection-heading">Connection</h2>
            <p>
              <span className="status-dot status-dot-success" aria-hidden="true" />
              Authenticated
            </p>
            {data.member && (
              <p className="muted">Trello member: {data.member.name}</p>
            )}
            <p className="muted">
              {data.workspaces.length} workspace(s), {data.personal_boards.length} personal board(s)
            </p>
          </section>

          <form className="settings-card settings-form" onSubmit={handleSave}>
            <h2>Destination</h2>
            {data.configured ? (
              <p className="muted">
                Saved: {data.configured.workspace_name || 'Personal board'} / {data.configured.board_name} / {data.configured.list_name}
              </p>
            ) : (
              <p className="muted">No Trello destination has been saved.</p>
            )}

            <label className="field">
              Workspace
              <select value={workspaceId} onChange={(event) => handleWorkspaceChange(event.target.value)} required>
                <option value="" disabled>Select a workspace or personal boards</option>
                {workspaceOptions.map((workspace) => (
                  <option value={workspace.id} key={workspace.id || 'personal'}>
                    {workspace.name}
                  </option>
                ))}
              </select>
            </label>

            <label className="field">
              Board
              <select
                value={boardId}
                onChange={(event) => handleBoardChange(event.target.value)}
                disabled={!selectedWorkspace}
                required
              >
                <option value="" disabled>Select a board</option>
                {boards.map((board) => (
                  <option value={board.id} key={board.id}>{board.name}</option>
                ))}
              </select>
            </label>

            <label className="field">
              Destination list
              <select
                value={listId}
                onChange={(event) => setListId(event.target.value)}
                disabled={!selectedBoard}
                required
              >
                <option value="" disabled>Select a list</option>
                {lists.map((list) => (
                  <option value={list.id} key={list.id}>{list.name}</option>
                ))}
              </select>
            </label>

            <div className="form-actions">
              <button
                className="button button-primary"
                type="submit"
                disabled={!workspaceId && !selectedWorkspace || !boardId || !listId || saving}
              >
                {saving ? 'Saving…' : 'Save destination'}
              </button>
            </div>
          </form>
        </div>
      ) : null}
    </section>
  )
}

export default TrelloSettingsPage
