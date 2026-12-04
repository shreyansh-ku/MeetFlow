/**
 * Phase 16A — Horizontal overflow check (ESM, plain playwright)
 *
 * Usage:
 *   cd frontend
 *   npm run check:overflow
 *
 * Or manually:
 *   node src/tests/overflow-check.js
 *
 * Environment variables:
 *   FRONTEND_URL  — base URL of the running frontend (default: http://localhost:5173)
 *   MEETING_ID    — optional; meeting detail page to check. When omitted the
 *                   script discovers the first meeting link on /meetings.
 *
 * Requirements: playwright must be installed (`npm install -D playwright`) and
 * Chromium downloaded (`npx playwright install chromium`). Both are dev-only;
 * the check never touches the backend, database, or prompts.
 *
 * Exit code 0 — all routes pass at all widths.
 * Exit code 1 — one or more routes/widths report scrollWidth > innerWidth.
 */

import { chromium } from 'playwright'

const BASE_URL = process.env.FRONTEND_URL ?? 'http://localhost:5173'
const STRESS_MODE = process.argv.includes('--stress') || process.env.OVERFLOW_STRESS === '1'

// Protected workspace routes from App.jsx
const STATIC_ROUTES = [
  { name: 'Landing (authed)', path: '/' },
  { name: 'Meetings', path: '/meetings' },
  { name: 'New meeting', path: '/meetings/new' },
  { name: 'Tasks', path: '/tasks' },
  { name: 'Decisions', path: '/decisions' },
  { name: 'Reminders', path: '/reminders' },
  { name: 'Digest', path: '/digest' },
  { name: 'People settings', path: '/settings/people' },
  { name: 'Members settings', path: '/settings/members' },
  { name: 'Users settings', path: '/settings/users' },
  { name: 'Trello settings', path: '/settings/trello' },
  { name: 'Slack settings', path: '/settings/slack' },
]

const WIDTHS = [320, 768, 1280]

function buildStressFixtures() {
  const url300 = (
    'https://storage-node-01.internal.meetflow-enterprise.example.com/artifacts/2026/11/30/' +
    'x'.repeat(300)
  ).slice(0, 300)
  const title120 =
    'Quarterly Infrastructure Architecture Review, Multi-Region Failover Testing & Incident Postmortem Synchronization 2026 Q4'
  const decision2000 = (
    `All production microservices across NA, EU, and APAC clusters must enforce strict idempotency keys and runbooks at ${url300} — ` +
    'compliance verification checkpoint and cross-region rollback rehearsal '.repeat(30)
  ).slice(0, 2000)
  const longProject = `Enterprise_Platform_Resilience_and_MultiRegion_Data_Replication_${'P'.repeat(40)}`
  const longWorkspace = 'Acme Global Platform Reliability & Enterprise Operations Workspace — Production Cluster North'
  const longEmail = 'alexandra.longname.principal-architect@engineering.meetflow-enterprise.example.com'
  const longPerson = 'Alexandra LongDisplayName PrincipalArchitect'
  const transcript5000 = Array.from(
    { length: 200 },
    (_, idx) =>
      `Alexandra: Segment ${idx + 1}: Reviewing migration checklist, failover timings, customer SLAs, and runbook links (${idx === 0 ? url300 : 'runbook-ok'}). Confirming rollback readiness.`,
  ).join('\n')

  const today = new Date().toISOString().slice(0, 10)
  const dueSoon = new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 10)

  const meetings = Array.from({ length: 25 }, (_, i) => ({
    id: `stress-meeting-${i}`,
    title: i === 0 ? title120 : `[${i}] ${title120.slice(0, 95)}`,
    meeting_date: today,
    project_id: longProject,
    analysis_status: 'completed',
    comparison_status: 'completed',
    conflict_detection_status: 'completed',
    proposed_task_count: i === 0 ? 10 : 0,
    approved_task_count: i === 0 ? 30 : 0,
    possible_change_count: i === 0 ? 30 : 0,
    created_at: new Date().toISOString(),
  }))

  const stressAnalysis = {
    summary: `Executive architecture review summary referencing ${url300}. ` + 'Detailed engineering coordination notes across all clusters. '.repeat(12),
    decisions: Array.from({ length: 30 }, (_, i) => ({
      decision: i === 0 ? decision2000 : `Decision #${i}: Enforce failover budget referencing ${i === 1 ? url300 : 'checkpoint'}.`,
      evidence_text: `Alexandra: Segment ${i + 1}: Evidence quote referencing ${url300}. ` + 'Confirmed across failover drills. '.repeat(6),
      confidence: 'high',
      speaker_name: longPerson,
      speaker_attribution_status: 'identified',
    })),
    action_items: [],
  }

  const tasks = Array.from({ length: 40 }, (_, i) => ({
    id: `stress-task-${i}`,
    meeting_id: 'stress-meeting-0',
    meeting_title: title120,
    description: `Task #${i}: Validate endpoint ${i < 3 ? url300 : 'health-check'} across multi-region clusters`,
    speaker_name: 'Alexandra',
    speaker_attribution_status: 'identified',
    owner: longPerson,
    owner_person_id: 'stress-person-1',
    owner_roster_status: 'matched',
    due_date: dueSoon,
    due_date_text: null,
    deadline_text: null,
    deadline_certainty: 'explicit',
    evidence_text: `Alexandra: Segment ${i}: Confirming delivery milestone referencing ${url300}. ` + 'Audit confirmed. '.repeat(5),
    confidence: 'high',
    approval_status: i < 30 ? 'approved' : 'proposed',
    task_status: 'pending',
    external_sync_status: 'never_synced',
    external_task_id: null,
    created_at: new Date().toISOString(),
  }))

  const decisions = Array.from({ length: 60 }, (_, i) => ({
    id: `stress-dec-${i}`,
    meeting_id: `stress-meeting-${i % 25}`,
    meeting_title: title120,
    meeting_date: today,
    project_id: longProject,
    text: i === 0 ? decision2000 : `Decision #${i}: Replication standard referencing ${i < 3 ? url300 : `policy-${i}`}`,
    source_quote: `Alexandra: Segment ${i}: Quoted evidence referencing ${url300}. ` + 'Verified across clusters. '.repeat(5),
    speaker_name: longPerson,
    status: 'active',
  }))

  const conflicts = Array.from({ length: 30 }, (_, i) => ({
    id: `stress-conflict-${i}`,
    classification: 'contradicts',
    resolution_status: 'unresolved',
    reason: `Conflict #${i}: Policy change contradicts prior freeze documented at ${url300}. ` + 'Multi-region architecture exception requires sign-off. '.repeat(5),
    similarity: 0.91,
    retrieval_method: 'embedding',
    earlier_decision_text: `Earlier decision #${i} referencing ${url300}`,
    new_decision_text: i === 0 ? decision2000 : `New decision #${i} referencing ${url300}`,
    earlier_source_quote: `Earlier quote ${i} referencing ${url300}. ` + 'Earlier consensus confirmed. '.repeat(4),
    new_source_quote: `New quote ${i} referencing ${url300}. ` + 'Current architecture review. '.repeat(4),
    earlier_meeting_date: today,
    new_meeting_date: today,
    earlier_speaker_name: longPerson,
    new_speaker_name: longPerson,
  }))

  const remindersList = tasks.slice(0, 30).map((t, i) => ({
    id: `stress-rem-${i}`,
    task_id: t.id,
    meeting_id: t.meeting_id,
    meeting_title: title120,
    description: t.description,
    owner: longPerson,
    due_date: dueSoon,
    reminder_type: 'before_due',
    status: 'pending',
    delivery_status: 'sent',
    delivery_channel: 'slack_dm',
  }))

  return {
    user: { id: 'stress-admin', email: longEmail, display_name: longPerson, role: 'admin', active: true, auth_provider: 'password' },
    workspace: { id: 'stress-ws-1', name: longWorkspace, role: 'owner', is_default: true },
    meetings,
    meetingDetail: { ...meetings[0], transcript: transcript5000, analysis: stressAnalysis },
    tasks,
    decisions,
    conflicts,
    reminders: { timezone: 'Asia/Kolkata', notifications: remindersList, upcoming: remindersList, overdue: [] },
    digest: {
      week_start: today,
      week_end: dueSoon,
      timezone: 'Asia/Kolkata',
      slack_configured: true,
      owners: [{
        person_id: 'stress-person-1',
        owner: longPerson,
        assigned: tasks.slice(0, 8),
        completed: [],
        pending: tasks.slice(0, 8),
        upcoming: tasks.slice(0, 8),
        overdue: [],
        decisions: decisions.slice(0, 8).map((d) => ({ ...d, decision: d.text })),
        changed_commitments: [],
        unresolved_conflicts: conflicts.slice(0, 8).map((c) => ({ ...c, meeting_id: 'stress-meeting-0', explanation: c.reason })),
      }],
    },
    people: [{
      id: 'stress-person-1',
      display_name: longPerson,
      aliases: ['Alexandra', 'AlexPrincipalArchitectureReviewerWithVeryLongAlias'],
      email: longEmail,
      timezone: 'Asia/Kolkata',
      trello_member_id: 'trello_member_id_very_long_hex_identifier_0000111122223333',
      slack_user_id: 'U_SLACK_ENTERPRISE_MEMBER_VERY_LONG_HANDLE_998877',
      active: true,
    }],
    members: {
      workspace_id: 'stress-ws-1',
      members: Array.from({ length: 6 }, (_, i) => ({
        user_id: i === 0 ? 'stress-admin' : `stress-u-${i}`,
        email: i === 0 ? longEmail : `member.${i}.long-organizational-handle@engineering.meetflow-enterprise.example.com`,
        display_name: i === 0 ? longPerson : `Member ${i} WithLongOrganizationalDisplayName`,
        user_role: i === 0 ? 'admin' : 'member',
        role: i === 0 ? 'owner' : 'member',
        status: i === 4 ? 'deactivated' : 'active',
        active: i !== 4,
        joined_at: new Date().toISOString(),
      })),
      invites: [{ id: 'inv-1', email: `pending.invite.${'x'.repeat(40)}@engineering.example.com`, role: 'admin', status: 'pending', created_at: new Date().toISOString() }],
    },
    users: Array.from({ length: 6 }, (_, i) => ({
      id: i === 0 ? 'stress-admin' : `stress-u-${i}`,
      email: i === 0 ? longEmail : `member.${i}.long-organizational-handle@engineering.meetflow-enterprise.example.com`,
      display_name: i === 0 ? longPerson : `Member ${i} WithLongOrganizationalDisplayName`,
      role: i === 0 ? 'admin' : 'member',
      auth_provider: i === 0 ? 'password' : 'google',
      active: i !== 5,
    })),
    trello: {
      configured: { workspace_id: 'tw-1', workspace_name: `Trello_${longWorkspace}`, board_id: 'tb-1', board_name: `Board_${longProject}`, list_id: 'tl-1', list_name: `List_${'Queue_'.repeat(8)}` },
      workspaces: [{ id: 'tw-1', name: `Trello_${longWorkspace}`, boards: [{ id: 'tb-1', name: `Board_${longProject}`, lists: [{ id: 'tl-1', name: `List_${'Queue_'.repeat(8)}` }] }] }],
      personal_boards: [],
      member: { name: longPerson },
    },
    slack: { configured: true, mode: 'bot_and_webhook', webhook_configured: true, bot_configured: true },
  }
}

async function installStressRoutes(page) {
  const f = buildStressFixtures()
  await page.route('**/api/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname
    if (!path.startsWith('/api/')) {
      return route.continue()
    }
    const fulfillJson = (body, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })

    if (path === '/api/auth/config') return fulfillJson({ password_login_enabled: true, google_enabled: true })
    if (path === '/api/auth/me') return fulfillJson({ user: f.user, csrf_token: 'stress-csrf' })
    if (path === '/api/workspaces') return fulfillJson([f.workspace])
    if (path.startsWith('/api/workspaces/') && path.endsWith('/members')) return fulfillJson(f.members)
    if (path === '/api/users') return fulfillJson(f.users)
    if (path === '/api/meetings') return fulfillJson(f.meetings)
    if (path === '/api/meetings/stress-meeting-0') return fulfillJson(f.meetingDetail)
    if (path === '/api/meetings/stress-meeting-0/tasks') return fulfillJson(f.tasks)
    if (path === '/api/meetings/stress-meeting-0/comparisons') return fulfillJson({ status: 'completed', earlier_meetings_count: 5, analyzed_earlier_meetings_count: 5, items: [] })
    if (path === '/api/meetings/stress-meeting-0/conflicts') return fulfillJson({ detection_status: 'completed', unresolved_count: f.conflicts.length, findings: f.conflicts })
    if (path === '/api/tasks') return fulfillJson(f.tasks.filter((t) => t.approval_status === 'approved'))
    if (path === '/api/decisions') {
      const pageNum = Number(url.searchParams.get('page') || '1')
      const pageSize = Number(url.searchParams.get('page_size') || '15')
      const start = (pageNum - 1) * pageSize
      return fulfillJson({
        items: f.decisions.slice(start, start + pageSize),
        total: f.decisions.length,
        page: pageNum,
        page_size: pageSize,
        pages: Math.ceil(f.decisions.length / pageSize),
      })
    }
    if (path === '/api/reminders') return fulfillJson(f.reminders)
    if (path === '/api/digests/weekly') return fulfillJson(f.digest)
    if (path === '/api/people') return fulfillJson(f.people)
    if (path === '/api/people/suggestions') return fulfillJson([{ name: 'UnmappedSuggestedContributorWithLongName', source_count: 4 }])
    if (path === '/api/trello/discovery') return fulfillJson(f.trello)
    if (path === '/api/settings/slack') return fulfillJson(f.slack)
    return fulfillJson({})
  })
}

async function authenticatePage(page) {
  const email = process.env.TEST_ADMIN_EMAIL || process.env.BOOTSTRAP_ADMIN_EMAIL || ''
  const password = process.env.TEST_ADMIN_PASSWORD || process.env.BOOTSTRAP_ADMIN_PASSWORD || ''
  if (!email || !password) {
    return false
  }
  await page.goto(`${BASE_URL}/login`, { waitUntil: 'networkidle' })
  const status = await page.evaluate(
    async ({ loginEmail, loginPassword }) => {
      const resp = await fetch('/api/auth/login', {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: loginEmail, password: loginPassword }),
      })
      return resp.status
    },
    { loginEmail: email, loginPassword: password },
  )
  return status === 200
}

// Collect every element whose bounding-box right edge exceeds the viewport.
// Runs inside the browser via page.evaluate().
function collectOffenders() {
  const viewportWidth = window.innerWidth
  const offenders = []
  document.querySelectorAll('*').forEach((el) => {
    const rect = el.getBoundingClientRect()
    if (rect.right > viewportWidth + 1) {
      const cls =
        typeof el.className === 'string' ? el.className.trim().slice(0, 80) : ''
      offenders.push({
        tag: el.tagName.toLowerCase(),
        id: el.id || '',
        cls,
        right: Math.round(rect.right),
        viewportWidth,
      })
    }
  })
  return offenders
}

function collectVerticalScrollers() {
  const scrollers = []
  document.querySelectorAll('*').forEach((el) => {
    const style = window.getComputedStyle(el)
    const isScrollableY = style.overflowY === 'auto' || style.overflowY === 'scroll'
    if (isScrollableY && el.scrollHeight > el.clientHeight) {
      const cls =
        typeof el.className === 'string' ? el.className.trim().slice(0, 80) : ''
      scrollers.push({
        tag: el.tagName.toLowerCase(),
        id: el.id || '',
        cls,
        scrollHeight: el.scrollHeight,
        clientHeight: el.clientHeight,
      })
    }
  })
  return scrollers
}

async function discoverMeetingPath(page) {
  // If the caller supplied a meeting ID, use it directly.
  if (process.env.MEETING_ID) {
    return `/meetings/${process.env.MEETING_ID}`
  }

  // Otherwise load /meetings at a neutral width and grab the first meeting link.
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto(`${BASE_URL}/meetings`, { waitUntil: 'networkidle' })

  // Meeting links are <a href="/meetings/<id}"> from the meetings table / card rows.
  const href = await page.evaluate(() => {
    const links = [...document.querySelectorAll('a[href]')]
    const link = links.find((a) =>
      /^\/meetings\/[^/]+$/.test(new URL(a.href, location.origin).pathname),
    )
    return link ? new URL(link.href, location.origin).pathname : null
  })

  return href ?? null
}

async function checkRoute(page, route, width) {
  await page.setViewportSize({ width, height: 900 })
  await page.goto(`${BASE_URL}${route.path}`, { waitUntil: 'networkidle' })

  // Allow one animation frame for any post-load layout adjustments.
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(r)))

  const scrollWidth = await page.evaluate(
    () => document.documentElement.scrollWidth,
  )
  const innerWidth = await page.evaluate(() => window.innerWidth)
  const horizontalPassed = scrollWidth <= innerWidth
  const verticalScrollers = await page.evaluate(collectVerticalScrollers)
  const scrollerPassed = verticalScrollers.length <= 1

  let escapedTexts = []
  if (STRESS_MODE) {
    escapedTexts = await page.evaluate(() => {
      const vw = window.innerWidth
      const main = document.querySelector('#main-content')
      const mainRect = main ? main.getBoundingClientRect() : null
      const escapes = []
      document.querySelectorAll('*').forEach((el) => {
        const style = window.getComputedStyle(el)
        if (style.display === 'none' || style.visibility === 'hidden') return
        const rect = el.getBoundingClientRect()
        if (rect.width === 0 || rect.height === 0) return
        const cls = typeof el.className === 'string' ? el.className.trim() : ''
        const tag = el.tagName.toLowerCase()
        if (cls.includes('sr-only') || (tag === 'thead' && vw <= 900)) return
        if (tag === 'input' || tag === 'textarea' || tag === 'select') return
        const isEllipsis = style.overflowX === 'hidden' && style.textOverflow === 'ellipsis'
        const inSidebar = Boolean(el.closest('.sidebar'))
        if (rect.right > vw + 2) {
          escapes.push({ tag, cls: cls.slice(0, 60), right: Math.round(rect.right), viewportWidth: vw })
        } else if (main && !inSidebar && mainRect && rect.right > mainRect.right + 2) {
          escapes.push({ tag, cls: cls.slice(0, 60), right: Math.round(rect.right), viewportWidth: Math.round(mainRect.right) })
        } else if (!isEllipsis && el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 2) {
          escapes.push({ tag, cls: cls.slice(0, 60), right: el.scrollWidth, viewportWidth: el.clientWidth })
        }
      })
      return escapes
    })
  }

  const passed = horizontalPassed && scrollerPassed && escapedTexts.length === 0

  let offenders = []
  if (!horizontalPassed) {
    offenders = await page.evaluate(collectOffenders)
  } else if (escapedTexts.length > 0) {
    offenders = escapedTexts.map((e) => ({ tag: e.tag, id: '', cls: e.cls, right: e.right, viewportWidth: e.viewportWidth }))
  }

  return {
    passed,
    horizontalPassed,
    scrollerPassed,
    escapedCount: escapedTexts.length,
    scrollWidth,
    innerWidth,
    offenders,
    verticalScrollers,
  }
}

async function main() {
  const browser = await chromium.launch({ headless: true })
  const context = await browser.newContext()
  const page = await context.newPage()

  const results = [] // { route, width, passed, scrollWidth, innerWidth, offenders }

  // Check public / and /login unauthenticated first (must NOT redirect away from /)
  if (!STRESS_MODE) {
    for (const publicRoute of [
      { name: 'Landing (public)', path: '/' },
      { name: 'Login (/login)', path: '/login' },
    ]) {
      for (const width of WIDTHS) {
        const result = await checkRoute(page, publicRoute, width)
        results.push({ route: publicRoute, width, ...result })
      }
    }
  }

  let authenticated = false
  if (STRESS_MODE) {
    page.on('pageerror', (err) => console.error('Stress pageerror:', err.message))
    page.on('console', (msg) => {
      if (msg.type() === 'error') console.error('Stress console error:', msg.text())
    })
    await installStressRoutes(page)
    authenticated = true
  } else {
    authenticated = await authenticatePage(page)
  }
  if (!authenticated) {
    console.warn(
      '⚠  TEST_ADMIN_EMAIL / TEST_ADMIN_PASSWORD not set or login failed; protected routes will redirect to /login.',
    )
  }

  // Discover the meeting detail path.
  const meetingPath = STRESS_MODE ? '/meetings/stress-meeting-0' : await discoverMeetingPath(page)

  const routes = [...STATIC_ROUTES]
  if (meetingPath) {
    routes.splice(2, 0, { name: 'Meeting detail', path: meetingPath })
  } else {
    console.warn(
      '⚠  No meeting link found on /meetings — meeting detail will not be checked.\n' +
        '   Run the backend with a seeded demo DB, or set MEETING_ID=<id>.',
    )
  }

  // ── Run checks ──────────────────────────────────────────────────────────────
  for (const route of routes) {
    for (const width of WIDTHS) {
      const result = await checkRoute(page, route, width)
      results.push({ route, width, ...result })
    }
  }

  if (authenticated) {
    await page.setViewportSize({ width: 1280, height: 600 })
    await page.goto(`${BASE_URL}/meetings`, { waitUntil: 'networkidle' })
    await page.evaluate(() => new Promise((r) => requestAnimationFrame(r)))
    const logoutCheck = await page.evaluate(() => {
      const btn = document.querySelector('.sidebar-logout-btn')
      if (!btn) {
        return {
          found: false,
          visible: false,
          detail: `logout button missing url=${location.pathname} text=${document.body.textContent.trim().slice(0, 140).replace(/\s+/g, ' ')}`,
        }
      }
      const rect = btn.getBoundingClientRect()
      const style = window.getComputedStyle(btn)
      const visible =
        style.display !== 'none' &&
        style.visibility !== 'hidden' &&
        rect.width > 0 &&
        rect.height > 0 &&
        rect.top >= 0 &&
        rect.bottom <= window.innerHeight &&
        rect.right <= window.innerWidth
      return {
        found: true,
        visible,
        detail: `bottom=${Math.round(rect.bottom)}<=${window.innerHeight}`,
      }
    })
    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
    const innerWidth = await page.evaluate(() => window.innerWidth)
    const horizontalPassed = scrollWidth <= innerWidth
    results.push({
      route: { name: 'Sidebar Logout (600h)', path: '/meetings' },
      width: 1280,
      passed: logoutCheck.visible && horizontalPassed,
      horizontalPassed,
      scrollerPassed: logoutCheck.visible,
      scrollWidth,
      innerWidth,
      offenders: [],
      verticalScrollers: [],
      extraDetail: logoutCheck.detail,
    })
  }

  await browser.close()

  // ── Print pass/fail table ───────────────────────────────────────────────────
  const colRoute = Math.max(
    'Route'.length,
    ...results.map((r) => r.route.name.length),
  )
  const colWidth = 7 // '@1280px'
  const colResult = 6 // 'RESULT'
  const colDetail = 'scrollWidth / innerWidth'.length

  const pad = (s, n) => String(s).padEnd(n)
  const divider =
    `+${'-'.repeat(colRoute + 2)}+${'-'.repeat(colWidth + 2)}+` +
    `${'-'.repeat(colResult + 2)}+${'-'.repeat(colDetail + 2)}+`

  console.log(`\nMeetFlow — Horizontal overflow check${STRESS_MODE ? ' (STRESS MODE)' : ''}\n`)
  console.log(divider)
  console.log(
    `| ${pad('Route', colRoute)} | ${pad('Width', colWidth)} | ` +
      `${pad('Result', colResult)} | ${pad('scrollWidth / innerWidth', colDetail)} |`,
  )
  console.log(divider)

  let anyFailed = false
  for (const r of results) {
    const result = r.passed ? '✅ PASS' : '❌ FAIL'
    const reasons = []
    if (!r.horizontalPassed) reasons.push(`OVERFLOW ${r.scrollWidth}>${r.innerWidth}`)
    if (!r.scrollerPassed) reasons.push(r.extraDetail ? `LOGOUT_HIDDEN(${r.extraDetail})` : `SCROLLERS=${r.verticalScrollers.length}>1`)
    if (r.escapedCount > 0) reasons.push(`ESCAPED=${r.escapedCount}`)
    const detail = r.passed
      ? r.extraDetail
        ? `${r.scrollWidth} <= ${r.innerWidth} | ${r.extraDetail}`
        : `${r.scrollWidth} <= ${r.innerWidth} | scrollers=${r.verticalScrollers.length}`
      : reasons.join(', ')
    console.log(
      `| ${pad(r.route.name, colRoute)} | ${pad(`@${r.width}px`, colWidth)} | ` +
        `${pad(result, colResult)} | ${pad(detail, colDetail)} |`,
    )
    if (!r.passed) {
      anyFailed = true
      const list = r.offenders.slice(0, 8)
      for (const o of list) {
        const selector = o.id
          ? `#${o.id}`
          : o.cls
            ? `.${o.cls.split(' ')[0]}`
            : o.tag
        console.log(
          `|   ${pad(`  → <${o.tag}> ${selector}  right=${o.right}px`, colRoute + colWidth + colResult + colDetail + 10)}|`,
        )
      }
      if (r.offenders.length > 8) {
        console.log(
          `|   ${pad(`  … and ${r.offenders.length - 8} more`, colRoute + colWidth + colResult + colDetail + 10)}|`,
        )
      }
      for (const s of r.verticalScrollers) {
        const selector = s.id
          ? `#${s.id}`
          : s.cls
            ? `.${s.cls.split(' ')[0]}`
            : s.tag
        console.log(
          `|   ${pad(`  → scroller <${s.tag}> ${selector}  ${s.scrollHeight}>${s.clientHeight}`, colRoute + colWidth + colResult + colDetail + 10)}|`,
        )
      }
    }
  }

  console.log(divider)

  const passed = results.filter((r) => r.passed).length
  const total = results.length
  console.log(`\n${passed}/${total} checks passed.\n`)

  if (anyFailed) {
    console.error('❌  Some routes failed horizontal overflow or single-scroller check.')
    process.exit(1)
  } else {
    console.log('✅  No horizontal overflow and at most one vertical scroller detected.')
    process.exit(0)
  }
}

main().catch((err) => {
  console.error('Fatal error:', err)
  process.exit(2)
})
