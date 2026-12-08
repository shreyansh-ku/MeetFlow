---
title: MeetFlow
sdk: docker
app_port: 7860
---

# MeetFlow

MeetFlow turns meeting transcripts into reviewable decisions and action items.

## Local development

### Backend

```powershell
cd backend
uv sync
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Health check: `http://127.0.0.1:8000/health`

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

### Responsive overflow check

With both servers running and the demo DB seeded, check that no route causes
horizontal scrolling at 320 px, 768 px, or 1280 px:

```powershell
cd frontend
npm run check:overflow
```

The script opens a headless Chromium browser (via the `playwright` dev
dependency), visits every route including the first meeting detail page, and
prints a pass/fail table. Exit code 0 means all clear; exit code 1 lists the
overflowing elements. Set `FRONTEND_URL` or `MEETING_ID` environment variables
to override defaults.

## Environment

From the project root, copy `.env.example` to `backend\.env` and set `GROQ_API_KEY` and `GROQ_MODEL` there. To enable Trello, also set `TRELLO_API_KEY` and `TRELLO_TOKEN`, optionally set `TRELLO_OWNER_MEMBER_IDS` as a JSON object such as `{"Mina":"member-id"}`, and select the destination list through the Trello Settings page. The example file contains placeholders only. Keep provider credentials in the backend environment; never put them in frontend code or frontend environment variables.

The backend exposes `POST /api/meetings/{meeting_id}/analyze` to extract a summary, decisions, and proposed action items, plus `POST /api/meetings/{meeting_id}/compare` to compare them with earlier meeting outcomes. Proposed actions are persisted separately from approved tasks; only the explicit review action adds a task to `GET /api/tasks`. Approved tasks can be filtered by status, owner, and meeting, and updated through `PATCH /api/tasks/{task_id}`. Users can edit or remove proposals and reject them without creating tracked tasks; approval/removal can be undone for 10 seconds. Comparison review choices are saved without changing either meeting's analysis.

Trello synchronization is separate from approval: `POST /api/tasks/{task_id}/sync-trello` creates a card only for an approved task. Repeated requests return the stored external card ID without creating a duplicate, while provider failures become visible retryable sync states.

Open **Trello** in the sidebar to authenticate, discover Workspaces, select a Board and Destination List, and save the selection. Discovery and configuration use backend-only credentials; no Workspace, Board, or List is selected automatically.

Open **Reminders** in the sidebar to view delivered notifications, upcoming deadlines, and overdue tasks. Set `REMINDER_TIMEZONE` to an IANA timezone such as `America/New_York`; invalid values fall back to UTC.

Open **Weekly digest** in the sidebar to view Monday–Sunday summaries grouped by owner. Navigate previous or next weeks; facts are generated only from persisted tasks, decisions, and comparisons.

### Optional Slack delivery

Slack delivery is optional; when unconfigured, MeetFlow operates in-app only. To enable Slack notifications, add credentials to `backend\.env` only (never expose them in frontend files or environment variables):

- `SLACK_WEBHOOK_URL`: Incoming Webhook URL for posting reminders and confirmed weekly digests to a channel.
- `SLACK_BOT_TOKEN` (optional): Bot User OAuth Token (`xoxb-...`) to send direct messages via `chat.postMessage` when a person's `slack_user_id` is configured on the **People** settings page; otherwise MeetFlow falls back to the incoming webhook.

Open **Slack** under Settings in the sidebar to check configuration status and send a test message. Deadline reminders deliver automatically when due (with retry/backoff and deduplication), while weekly digests require clicking **Send digest to Slack**, inspecting the exact message preview, and confirming.

### Decision memory

MeetFlow keeps extracted decisions in a separate SQLite decision-memory table and backfills existing completed meeting analyses idempotently at startup. Related decisions can be inspected with `GET /api/decisions/{decision_id}/related`; this endpoint only retrieves candidates and does not classify or change any decision.

Decision similarity uses the local `all-MiniLM-L6-v2` sentence-transformers model with float32 vectors in SQLite and cosine similarity. The model loads lazily on first use and may be downloaded from Hugging Face the first time. If embedding setup or inference fails, retrieval falls back to token overlap and reports `token_overlap`; otherwise results report `embedding`. Set `DECISION_MIN_SIMILARITY` to a number from `0` to `1` to tune the minimum score (default `0.25`).

Use the optional **Project** field when creating a meeting, or edit it from that meeting's detail page. An unscoped meeting searches earlier decisions across all projects. A scoped meeting searches decisions from the same project and unscoped legacy meetings, never another named project. Superseded and rejected decisions are excluded; active and excepted decisions can be retrieved.

After analysis, MeetFlow checks each new decision against up to five related earlier decisions. Findings and their source quotes are saved separately from the original analyses and comparisons. Review and resolve contradicting or superseding findings on the meeting page; choosing **Keep earlier**, **Replace with new**, or **Mark exception** updates decision memory and records an audit entry. A failed check does not discard the analysis and can be retried with `POST /api/meetings/{meeting_id}/conflicts/retry`. Use `GET /api/meetings/{meeting_id}/conflicts` to inspect findings, `GET /api/decisions/{decision_id}/history` for decision history, and `POST /api/conflicts/{finding_id}/resolve` to record a resolution. `unrelated` findings are stored but hidden by default. Proposed tasks linked to unresolved conflicts display a warning but remain approvable.

Open **Decisions** in the sidebar for the searchable, filterable decision log. It includes source quotes, speaker and meeting links, supersession links, status, and expandable resolution history.

### Live evaluation harness

The optional live evaluation uses only the labelled synthetic dataset in `backend\eval\dataset.json`. It runs the analysis, deadline resolution, decision indexing/retrieval, and conflict classification pipeline against a fresh temporary SQLite database; that database is removed after each run and the harness refuses the project database paths. It is not invoked by pytest.

From `backend`, run:

```powershell
uv run python -m eval.run
uv run python -m eval.run --limit 10 --runs 2
```

The 15-meeting run made 29 Groq requests in the latest successful measured run (an earlier run made 44); the count varies with transcript splitting and structured-output retries. The runner prints the measured request count. Results are written to `backend\eval\results\<timestamp>.json` and `backend\eval\EVALUATION.md`. Review the measured metrics and quoted failures there; the small synthetic dataset and model variance do not establish production accuracy.

### Offline demo seed

From `backend`, create the isolated demo database and run the app against it:

```powershell
uv run python -m scripts.seed_demo --database .\meetflow_demo.db
$env:DATABASE_PATH = ".\meetflow_demo.db"
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The seed creates three labelled meetings and an unresolved M3-versus-M1 conflict using local fake embeddings and an injected classifier; it makes no Groq call. The operation is idempotent. It refuses to modify an existing non-demo database unless `--allow-existing` is supplied; that flag adds the demo records and does not replace existing rows.

### Relative deadline convention

Relative meeting deadlines are resolved in Python, not by the language model. The meeting date is the base and `REMINDER_TIMEZONE` supplies the IANA workspace timezone. `tomorrow` means base + 1 day; `in two weeks` means base + 14 days; `EOD` means the meeting date; `end of month` means the final calendar day; and `end of week` means Friday of the meeting's ISO week.

`next Friday` means Friday of the next calendar week. `this Friday` means Friday of the meeting's calendar week, or the next Friday if that Friday has passed. Bare weekdays use the next occurrence; if the meeting is on that same weekday, the deadline is `ambiguous` because both today/soon and next-week readings are valid. Unknown phrases such as "soon" or "after the launch" are also `ambiguous`. Ambiguous tasks cannot be approved until a calendar date is confirmed or entered.

The original phrase remains in `deadline_text`/`due_date_text`, while the resolved date is stored in `due_date`. `deadline_certainty` is `explicit`, `resolved`, `ambiguous`, or `none`.

Numeric deadlines follow a **day-first (`dd-mm-yyyy`, `dd/mm/yyyy`, `dd.mm.yyyy`)** convention (matching the New meeting form), alongside ISO `yyyy-mm-dd` and month-name formats (`2 Dec 2026`, `December 2, 2026`). Yearless forms (`by 2/12`, `2nd December`) resolve using the meeting's year as `resolved` (or remain `ambiguous` if the meeting has no date), and invalid calendar dates remain `ambiguous`.

## Production deployment (single service)

The root `Dockerfile` builds the frontend and runs it from the FastAPI service.
The backend serves `frontend/dist`, including SPA route fallback; `/api/*` and
`/health` remain backend endpoints. The image pre-downloads the local
`all-MiniLM-L6-v2` embedding model and runs Uvicorn as a non-root user with one
worker. Keep one service replica: SQLite and the in-process reminder poller are
not safe for horizontally scaled instances.

The backend lock resolves PyTorch from the CPU-only index on Linux, avoiding
CUDA/NVIDIA wheels in the container. Windows and macOS development continue
using the standard PyPI PyTorch packages; `sentence-transformers` and the
`all-MiniLM-L6-v2` embedding workflow are unchanged.

Configure these environment-variable **names** in the hosting platform; keep
credentials out of frontend build variables and source files:

- Required: `ENVIRONMENT`, `SESSION_SECRET`, `GOOGLE_CLIENT_ID`,
  `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, `ALLOWED_ORIGINS`,
  `FRONTEND_URL`, and `BOOTSTRAP_ADMIN_EMAIL`.
- Optional integrations: `GROQ_API_KEY`, `GROQ_MODEL`, `TRELLO_API_KEY`,
  `TRELLO_TOKEN`, `SLACK_WEBHOOK_URL`, and `SLACK_BOT_TOKEN`.
- Persistent storage and backup: `DATABASE_PATH` and `BACKUP_PATH`.
- `ALLOW_PASSWORD_LOGIN` defaults to false in production. Do not enable
  `AUTH_DISABLED`. When Google OAuth is configured, the first admin can be
  bootstrapped with `BOOTSTRAP_ADMIN_EMAIL` without setting
  `BOOTSTRAP_ADMIN_PASSWORD`.

### Render

1. Create a Web Service from the repository and select Docker as the runtime.
2. Attach a persistent disk mounted at `/data`; set `DATABASE_PATH` to the
   database file on that disk. Keep the service at one instance.
3. Configure the required environment-variable names above in the service's
   Environment settings. Use `https://<domain>/api/auth/google/callback` as
   the Authorized redirect URI in Google Cloud Console and for
   `GOOGLE_REDIRECT_URI`.
4. Set the health check path to `/health`, deploy, and verify Google login and
   the meeting workflow.

### Railway

1. Create a service from the repository and deploy it using the root Dockerfile.
2. Attach a Railway volume mounted at `/data`; set `DATABASE_PATH` to the
   database file on that volume. Keep one service replica.
3. Configure the required environment-variable names above. Register
   `https://<domain>/api/auth/google/callback` as the Google Console
   Authorized redirect URI and use it for `GOOGLE_REDIRECT_URI`.
4. Configure `/health` as the health check path, deploy, and verify Google
   login and the meeting workflow.

Use the platform's persistent-volume snapshots or run the backup utility
against the mounted database. `BACKUP_PATH` selects the output directory for
the utility; it creates the directory if needed. Keep backups off the service's
ephemeral filesystem and periodically test a restore:

```powershell
python .\scripts\backup_sqlite.py
```

The hosting platform must trust its proxy's `X-Forwarded-Proto` header so
HTTPS redirects and Secure cookies work correctly. The container enables
Uvicorn proxy-header handling for the platform proxy.

Rotate `SESSION_SECRET` and provider credentials through the platform's
environment settings when required, then restart/redeploy the service. Never
include secret values in deployment documentation, build arguments, or
frontend assets.

### Hugging Face Spaces

1. Create a Space with the Docker SDK and connect or push this repository. The
   root README metadata configures the app port as `7860`; the container also
   honors the platform-provided `PORT`.
2. Add persistent storage mounted at `/data` if the Space needs to preserve
   SQLite across restarts. When `/data` is writable, the container defaults
   `DATABASE_PATH` to `/data/meetflow.db`; otherwise it falls back to
   `/tmp/meetflow.db`, which is ephemeral. Set `DATABASE_PATH` explicitly only
   when you need a different location.
3. Configure the production environment variable names listed above using the
   Space's Variables and Secrets settings. Set `GOOGLE_REDIRECT_URI` and the
   Google Console Authorized redirect URI to
   `https://<space-domain>/api/auth/google/callback`. Configure
   `ALLOWED_ORIGINS` and `FRONTEND_URL` for the Space's HTTPS origin.
4. Optionally set `DEMO_SEED` to `true` to add the offline demo meetings on
   startup only when the database contains no meetings. Leave it unset to keep
   the Space empty. The seed uses the default workspace and makes no provider
   calls.
5. Confirm the Space health check at `/health`. Keep a single Space replica:
   SQLite and the in-process reminder poller are not horizontally scalable.

Run a local release smoke check against the active frontend and backend:

```powershell
.\scripts\release-check.ps1
```

The transcript is treated as untrusted input, extracted evidence is checked against the saved transcript, and provider calls stay on the backend. Comparison evidence is copied from persisted meeting analysis and never overwrites earlier records. On startup, previously analyzed meetings are backfilled into proposed task records idempotently; backfill does not approve any tasks.

Analysis and comparison requests are synchronous in this MVP. The UI shows the active request and its result or failure, but does not simulate intermediate processing stages.

## Security

### What is protected
- **CORS allowlist:** `ALLOWED_ORIGINS` accepts explicit origins only; wildcards (`*`) are stripped and credentials are allowed solely for listed origins.
- **Request limits & rate limiting:** Request bodies are capped at 256 KB (`MAX_BODY_BYTES`), transcripts at 200 KB (`POST /api/meetings` returns JSON `413`), and expensive/external endpoints (`analyze`, `conflicts/retry`, `settings/slack/test`, `digests/weekly/send`, `sync-trello`) enforce per-client sliding-window rate limits (`429` with `Retry-After`).
- **Headers & built-frontend CSP:** Responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, and `Strict-Transport-Security` when `ENVIRONMENT=production`. Production builds inject a conservative `<meta http-equiv="Content-Security-Policy">` into `frontend/dist/index.html`.
- **Generic JSON errors & secret isolation:** Unhandled exceptions return `{"detail": "An internal error occurred."}` with no stack traces or file paths. Groq, Trello, Slack, and admin secrets live strictly in `backend/.env` and are redacted from errors and logs (`npm run scan:secrets` checks the built bundle).
- **Injection & approval boundaries:** React auto-escapes rendered text (`dangerouslySetInnerHTML`/`innerHTML` are disallowed), SQLite queries use bound parameters, and transcripts are isolated as untrusted input—no model response can approve tasks or trigger external syncs.
- **SQLite placement & backups:** Set `DATABASE_PATH` to storage outside any web-served directory in production. Create offline snapshots with `python .\scripts\backup_sqlite.py` or download a consistent online backup via `GET /api/admin/backup` with header `X-Admin-Secret: <ADMIN_SECRET>` (disabled with `503` when `ADMIN_SECRET` is unset).

### Role matrix
| Role | Access |
|---|---|
| **Workspace user (unauthenticated local/LAN)** | Full access to meetings, review proposals, tasks, decisions, reminders, digests, roster, and Slack/Trello triggers |
| **Admin backup operator (`X-Admin-Secret`)** | Everything above plus `GET /api/admin/backup` consistent SQLite snapshot download |
| **Backend service integrations** | Outbound-only calls to Groq, Trello, and Slack using backend environment credentials |

### What is NOT protected (known MVP limits)
- Single-instance SQLite deployment with no horizontal scaling.
- No user accounts, login, SSO, or 2FA; network-level access control (localhost/VPN/reverse-proxy auth) is assumed.
- No per-user RBAC, tenant isolation, or row-level permissions.
- No separate immutable user-identity audit log for UI edits (conflict resolutions record decision audit entries without user identity).

### Rotating credentials
1. Update `GROQ_API_KEY`, `TRELLO_API_KEY` / `TRELLO_TOKEN`, `SLACK_WEBHOOK_URL` / `SLACK_BOT_TOKEN`, `SESSION_SECRET`, `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`, or `ADMIN_SECRET` in `backend/.env` (or your host's secret store).
2. Restart the FastAPI backend process so new requests load the rotated values.

### Google OAuth login setup (Phase 18A-2)
1. In **Google Cloud Console**, open **APIs & Services → OAuth consent screen**, choose **External** (or Internal for Workspace), and add your test accounts under **Test users** while in Testing mode.
2. Open **APIs & Services → Credentials → Create Credentials → OAuth client ID**, select **Web application**, and add `http://localhost:8000/api/auth/google/callback` to **Authorized redirect URIs**.
3. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI=http://localhost:8000/api/auth/google/callback`, `ALLOWED_EMAILS` (comma-separated invited member emails, or invite users as an admin), and optional `GOOGLE_ALLOWED_DOMAIN` in `backend/.env`.
4. **Manual verification:** start the backend, open `http://localhost:8000/api/auth/google/login` in a browser, sign in with an invited/allowed Google account, confirm you are redirected and receive the `meetflow_session` cookie, and verify `GET http://localhost:8000/api/auth/me` returns your user profile.
