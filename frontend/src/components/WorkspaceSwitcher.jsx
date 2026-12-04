import { useEffect, useId, useRef, useState } from 'react'
import { Building2, Check, ChevronDown, Plus, X } from 'lucide-react'
import { useWorkspace } from '../auth/useWorkspace.js'

export function WorkspaceSwitcher() {
  const {
    workspaces,
    activeWorkspace,
    loading,
    switchWorkspace,
    createAndSwitchWorkspace,
  } = useWorkspace()
  const [menuOpen, setMenuOpen] = useState(false)
  const [dialogOpen, setDialogOpen] = useState(false)
  const [workspaceName, setWorkspaceName] = useState('')
  const [creating, setCreating] = useState(false)
  const [createError, setCreateError] = useState('')
  const containerRef = useRef(null)
  const nameInputRef = useRef(null)
  const menuId = useId()
  const dialogTitleId = useId()

  useEffect(() => {
    if (!menuOpen) return
    function handleOutsideClick(event) {
      if (containerRef.current && !containerRef.current.contains(event.target)) {
        setMenuOpen(false)
      }
    }
    function handleKeyDown(event) {
      if (event.key === 'Escape') {
        setMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', handleOutsideClick)
    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('mousedown', handleOutsideClick)
      document.removeEventListener('keydown', handleKeyDown)
    }
  }, [menuOpen])

  useEffect(() => {
    if (!dialogOpen) return
    const timer = setTimeout(() => {
      nameInputRef.current?.focus()
    }, 10)
    function handleEscape(event) {
      if (event.key === 'Escape' && !creating) {
        setDialogOpen(false)
      }
    }
    document.addEventListener('keydown', handleEscape)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('keydown', handleEscape)
    }
  }, [dialogOpen, creating])

  function openCreateDialog() {
    setMenuOpen(false)
    setWorkspaceName('')
    setCreateError('')
    setDialogOpen(true)
  }

  async function handleCreateSubmit(event) {
    event.preventDefault()
    const trimmed = workspaceName.trim()
    if (!trimmed) {
      setCreateError('Enter a workspace name.')
      return
    }
    setCreating(true)
    setCreateError('')
    try {
      await createAndSwitchWorkspace(trimmed)
      setDialogOpen(false)
      setWorkspaceName('')
    } catch (err) {
      setCreateError(err?.message || 'Could not create workspace.')
    } finally {
      setCreating(false)
    }
  }

  const currentName = loading
    ? 'Loading workspace…'
    : activeWorkspace?.name || 'Workspace'
  const currentRole = activeWorkspace?.role || 'member'

  return (
    <div className="workspace-switcher" ref={containerRef}>
      <button
        type="button"
        className="workspace-trigger"
        title={`${currentName} (${currentRole})`}
        aria-expanded={menuOpen}
        aria-haspopup="listbox"
        aria-controls={menuId}
        aria-label={`Switch workspace: ${currentName} (${currentRole})`}
        onClick={() => setMenuOpen((prev) => !prev)}
      >
        <Building2 size={16} className="workspace-trigger-icon" aria-hidden="true" />
        <span className="workspace-trigger-meta">
          <span className="workspace-trigger-name" title={currentName}>{currentName}</span>
          {activeWorkspace && (
            <span className="status-chip workspace-role-badge" title={currentRole}>{currentRole}</span>
          )}
        </span>
        <ChevronDown
          size={16}
          className={`workspace-trigger-chevron ${menuOpen ? 'open' : ''}`}
          aria-hidden="true"
        />
      </button>

      {menuOpen && (
        <div
          id={menuId}
          className="workspace-menu popover-enter"
          role="listbox"
          aria-label="Workspaces"
        >
          <p className="workspace-menu-label">Workspaces</p>
          <div className="workspace-menu-items">
            {workspaces.map((ws) => {
              const selected = activeWorkspace?.id === ws.id
              return (
                <button
                  key={ws.id}
                  type="button"
                  role="option"
                  title={`${ws.name} (${ws.role})`}
                  aria-selected={selected}
                  className={`workspace-menu-item ${selected ? 'active' : ''}`}
                  onClick={() => {
                    switchWorkspace(ws.id)
                    setMenuOpen(false)
                  }}
                >
                  <span className="workspace-menu-item-main">
                    <span className="workspace-menu-item-name" title={ws.name}>{ws.name}</span>
                    <span className="status-chip workspace-role-badge" title={ws.role}>{ws.role}</span>
                  </span>
                  {selected && <Check size={16} aria-hidden="true" />}
                </button>
              )
            })}
          </div>
          <div className="workspace-menu-footer">
            <button
              type="button"
              className="workspace-create-trigger"
              onClick={openCreateDialog}
            >
              <Plus size={16} aria-hidden="true" />
              Create workspace
            </button>
          </div>
        </div>
      )}

      {dialogOpen && (
        <div
          className="modal-backdrop modal-backdrop-enter"
          role="presentation"
          onClick={(event) => {
            if (event.target === event.currentTarget && !creating) {
              setDialogOpen(false)
            }
          }}
        >
          <div
            className="modal-dialog modal-dialog-enter"
            role="dialog"
            aria-modal="true"
            aria-labelledby={dialogTitleId}
          >
            <div className="modal-header">
              <h2 id={dialogTitleId}>Create workspace</h2>
              <button
                type="button"
                className="button button-secondary modal-close-btn"
                aria-label="Close dialog"
                disabled={creating}
                onClick={() => setDialogOpen(false)}
              >
                <X size={16} aria-hidden="true" />
              </button>
            </div>
            <p className="muted">
              Workspaces isolate meetings, tasks, decision memory, and team members.
            </p>
            {createError && (
              <div className="notice notice-error" role="alert">
                <p>{createError}</p>
              </div>
            )}
            <form className="modal-form" onSubmit={handleCreateSubmit}>
              <label className="field">
                Workspace name
                <input
                  ref={nameInputRef}
                  type="text"
                  value={workspaceName}
                  onChange={(e) => setWorkspaceName(e.target.value)}
                  required
                  maxLength={120}
                  placeholder="e.g. Product Launch Team"
                />
              </label>
              <div className="modal-actions">
                <button
                  type="button"
                  className="button button-secondary"
                  disabled={creating}
                  onClick={() => setDialogOpen(false)}
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="button button-primary"
                  disabled={creating || !workspaceName.trim()}
                >
                  {creating ? 'Creating…' : 'Create workspace'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  )
}
