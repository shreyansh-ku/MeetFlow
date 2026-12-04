import { BrowserRouter, Link, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom'
import {
  Bell,
  BookOpenText,
  CalendarRange,
  FileText,
  ListChecks,
  LogOut,
  MessageSquare,
  Settings,
  UserCheck,
  UserCog,
  Users,
} from 'lucide-react'
import { AdminRoute, AuthProvider, ProtectedRoute } from './auth/AuthContext.jsx'
import { useAuth } from './auth/useAuth.js'
import { WorkspaceAdminRoute, WorkspaceProvider } from './auth/WorkspaceContext.jsx'
import { useWorkspace } from './auth/useWorkspace.js'
import { canAccessWorkspaceNavItem } from './auth/routeGuards.js'
import { WorkspaceSwitcher } from './components/WorkspaceSwitcher.jsx'
import DecisionLogPage from './pages/DecisionLogPage.jsx'
import DigestPage from './pages/DigestPage.jsx'
import LandingPage from './pages/LandingPage.jsx'
import LoginPage from './pages/LoginPage.jsx'
import MeetingDetailPage from './pages/MeetingDetailPage.jsx'
import MeetingsPage from './pages/MeetingsPage.jsx'
import MembersSettingsPage from './pages/MembersSettingsPage.jsx'
import NewMeetingPage from './pages/NewMeetingPage.jsx'
import PeopleSettingsPage from './pages/PeopleSettingsPage.jsx'
import RemindersPage from './pages/RemindersPage.jsx'
import SlackSettingsPage from './pages/SlackSettingsPage.jsx'
import TasksPage from './pages/TasksPage.jsx'
import TrelloSettingsPage from './pages/TrelloSettingsPage.jsx'
import UsersSettingsPage from './pages/UsersSettingsPage.jsx'

function AppShell() {
  const { user, logout } = useAuth()
  const { activeWorkspace, activeWorkspaceId, workspaceVersion } = useWorkspace()
  const location = useLocation()

  const canManageWorkspace = canAccessWorkspaceNavItem(user, activeWorkspace, 'workspace_admin')
  const isGlobalAdmin = canAccessWorkspaceNavItem(user, activeWorkspace, 'global_admin')
  const transitionKey = `${activeWorkspaceId || 'default'}-${workspaceVersion}-${location.pathname}`

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to content</a>
      <nav className="sidebar" aria-label="Main navigation">
        <Link className="wordmark" to="/">MeetFlow</Link>
        <WorkspaceSwitcher />
        <Link className="button button-primary new-meeting-link" to="/meetings/new">
          New meeting
        </Link>
        <div className="nav-links" tabIndex={0} aria-label="Workspace and settings navigation">
          <div className="nav-section" role="group" aria-labelledby="nav-section-workspace">
            <span id="nav-section-workspace" className="nav-section-label">Workspace</span>
            <NavLink to="/meetings" end title="Meetings" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <FileText size={20} aria-hidden="true" />
              <span className="nav-link-label">Meetings</span>
            </NavLink>
            <NavLink to="/tasks" title="Tasks" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <ListChecks size={20} aria-hidden="true" />
              <span className="nav-link-label">Tasks</span>
            </NavLink>
            <NavLink to="/decisions" title="Decisions" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <BookOpenText size={20} aria-hidden="true" />
              <span className="nav-link-label">Decisions</span>
            </NavLink>
            <NavLink to="/reminders" title="Reminders" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <Bell size={20} aria-hidden="true" />
              <span className="nav-link-label">Reminders</span>
            </NavLink>
            <NavLink to="/digest" title="Weekly digest" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <CalendarRange size={20} aria-hidden="true" />
              <span className="nav-link-label">Weekly digest</span>
            </NavLink>
          </div>
          <div className="nav-section" role="group" aria-labelledby="nav-section-settings">
            <span id="nav-section-settings" className="nav-section-label">Settings</span>
            <NavLink to="/settings/people" title="People" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
              <Users size={20} aria-hidden="true" />
              <span className="nav-link-label">People</span>
            </NavLink>
            {canManageWorkspace && (
              <>
                <NavLink to="/settings/members" title="Members" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
                  <UserCheck size={20} aria-hidden="true" />
                  <span className="nav-link-label">Members</span>
                </NavLink>
                <NavLink to="/settings/trello" title="Trello" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
                  <Settings size={20} aria-hidden="true" />
                  <span className="nav-link-label">Trello</span>
                </NavLink>
                <NavLink to="/settings/slack" title="Slack" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
                  <MessageSquare size={20} aria-hidden="true" />
                  <span className="nav-link-label">Slack</span>
                </NavLink>
              </>
            )}
            {isGlobalAdmin && (
              <NavLink to="/settings/users" title="Users" className={({ isActive }) => isActive ? 'nav-link active' : 'nav-link'}>
                <UserCog size={20} aria-hidden="true" />
                <span className="nav-link-label">Users</span>
              </NavLink>
            )}
          </div>
        </div>
        {user && (
          <div className="sidebar-user-card">
            <div className="sidebar-user-info">
              <strong className="sidebar-user-name" title={user.name || user.display_name || user.email}>
                {user.name || user.display_name || user.email}
              </strong>
              <span className="sidebar-user-email" title={user.email}>{user.email}</span>
              <span className={`status-chip ${user.role === 'admin' ? 'status-approved' : 'status-proposed'}`} title={user.role}>
                {user.role}
              </span>
            </div>
            <button
              type="button"
              className="button button-secondary button-sm sidebar-logout-btn"
              onClick={logout}
            >
              <LogOut size={16} aria-hidden="true" />
              Logout
            </button>
          </div>
        )}
      </nav>
      <main id="main-content" className="main-content" tabIndex={0}>
        <div key={transitionKey} className="page-transition">
          <Outlet key={`${activeWorkspaceId || 'default'}-${workspaceVersion}`} />
        </div>
      </main>
    </div>
  )
}

function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <WorkspaceProvider>
          <Routes>
            <Route path="/" element={<LandingPage />} />
            <Route path="/login" element={<LoginPage />} />
            <Route
              element={(
                <ProtectedRoute>
                  <AppShell />
                </ProtectedRoute>
              )}
            >
              <Route path="/meetings" element={<MeetingsPage />} />
              <Route path="/meetings/new" element={<NewMeetingPage />} />
              <Route path="/meetings/:meetingId" element={<MeetingDetailPage />} />
              <Route path="/tasks" element={<TasksPage />} />
              <Route path="/decisions" element={<DecisionLogPage />} />
              <Route path="/reminders" element={<RemindersPage />} />
              <Route path="/digest" element={<DigestPage />} />
              <Route path="/settings/people" element={<PeopleSettingsPage />} />
              <Route path="/people" element={<PeopleSettingsPage />} />
              <Route
                path="/settings/members"
                element={(
                  <WorkspaceAdminRoute>
                    <MembersSettingsPage />
                  </WorkspaceAdminRoute>
                )}
              />
              <Route
                path="/settings/users"
                element={(
                  <AdminRoute>
                    <UsersSettingsPage />
                  </AdminRoute>
                )}
              />
              <Route
                path="/settings/trello"
                element={(
                  <WorkspaceAdminRoute>
                    <TrelloSettingsPage />
                  </WorkspaceAdminRoute>
                )}
              />
              <Route
                path="/settings/slack"
                element={(
                  <WorkspaceAdminRoute>
                    <SlackSettingsPage />
                  </WorkspaceAdminRoute>
                )}
              />
            </Route>
          </Routes>
        </WorkspaceProvider>
      </AuthProvider>
    </BrowserRouter>
  )
}

export default App
