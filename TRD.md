# MeetFlow — Technical Requirements Document (TRD)

## 1. Architecture summary
Use a small, understandable client-server architecture:

- React frontend for meeting entry, analysis review, comparison, and task tracking.
- FastAPI backend for API routes, orchestration, Groq calls, validation, and persistence.
- Groq API for LLM-based transcript analysis and comparison where appropriate.
- Pydantic for request/response and model-output validation.
- SQLite for meetings, decisions, proposed tasks, approved tasks, and comparison records.
- Orchestration remains direct FastAPI-to-service code. Do not introduce LangGraph; use small, testable Python functions and existing services.

Do not add infrastructure unless a concrete MVP requirement needs it.

## 2. Technology stack
| Layer | Technology |
|---|---|
| IDE / coding workflow | VS Code + Codex |
| Frontend | React + Vite |
| Styling | Tailwind CSS, following Design.md |
| Backend | Python + FastAPI |
| Schemas | Pydantic |
| LLM | Groq API |
| Database | SQLite |
| Tests | Python test framework and frontend checks appropriate to inspected setup |

Codex must inspect the repository and environment before choosing exact versions or adding dependencies.

## 3. Suggested repository layout
Adapt this to the existing repository; do not blindly overwrite it.

```text
MeetFlow/
├── Context.md
├── PRD.md
├── TRD.md
├── PLAN.md
├── Design.md
├── README.md
├── .gitignore
├── .env.example
├── frontend/
│   ├── package.json
│   └── src/
└── backend/
    ├── pyproject.toml or requirements.txt
    └── app/
        ├── main.py
        ├── api/
        ├── schemas/
        ├── services/
        ├── db/
        └── tests/
```

## 4. Backend responsibilities
- Validate incoming requests.
- Store meeting records.
- Call Groq using server-side credentials.
- Parse and validate structured model output.
- Retrieve relevant historical records.
- Compare current and historical commitments.
- Store proposed tasks separately from approved tasks, or enforce an equivalent explicit status transition.
- Expose task status updates.
- Return clear errors without leaking secrets.

## 5. Frontend responsibilities
- Collect meeting title/date/transcript.
- Display loading, success, empty, and error states.
- Render summary, decisions, candidate tasks, and evidence.
- Let the user edit/remove proposed tasks.
- Provide explicit approval/cancel actions.
- Display historical comparisons.
- Display approved tasks and allow status changes.
- Never contain the Groq API key.

## 6. API contract (proposed)
Codex may refine these after inspecting the codebase, but must document any changes.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Service health |
| POST | `/api/meetings` | Create and persist a meeting |
| GET | `/api/meetings` | List meetings |
| GET | `/api/meetings/{meeting_id}` | Meeting details and analysis |
| POST | `/api/meetings/{meeting_id}/analyze` | Extract and persist a meeting analysis |
| GET | `/api/meetings/{meeting_id}/comparisons` | Historical comparison results |
| POST | `/api/meetings/{meeting_id}/compare` | Compare analysis with relevant earlier meeting items |
| GET | `/api/meetings/{meeting_id}/tasks` | List a meeting's reviewable task records |
| PATCH | `/api/meetings/{meeting_id}/tasks/{task_id}` | Edit a proposed task before approval |
| POST | `/api/meetings/{meeting_id}/tasks/{task_id}/approve` | Explicitly approve a proposed task |
| POST | `/api/meetings/{meeting_id}/tasks/{task_id}/reject` | Reject a proposed task |
| DELETE | `/api/meetings/{meeting_id}/tasks/{task_id}` | Remove a proposal (soft removal; undoable for 10 seconds) |
| POST | `/api/meetings/{meeting_id}/tasks/{task_id}/undo` | Undo approval/removal within 10 seconds |
| POST | `/api/meetings/{meeting_id}/comparisons/{comparison_id}/decision` | Save a human comparison decision |
| GET | `/api/tasks` | List explicitly approved tasks |
| PATCH | `/api/tasks/{task_id}` | Update an approved task's execution status |

Use consistent JSON response shapes and HTTP status codes. Do not create every route before the core workflow is understood.

## 7. Data model (logical)
### Meeting
- id
- title
- meeting_date (nullable)
- transcript (or carefully managed transcript text)
- summary
- created_at
- analysis_status
- analysis_json (validated summary, decisions, action-item candidates; null until analysis succeeds)
- list response includes derived proposed_task_count, approved_task_count, and possible_change_count
- comparison_status (not_started, processing, completed, failed)

### Decision
- id
- meeting_id
- decision_text
- speaker_name (nullable; derived from a labelled evidence excerpt)
- speaker_attribution_status (identified, unknown, ambiguous)
- evidence_text
- created_at

### Task
- id
- meeting_id
- source_item_key (stable extracted action-item identity within its meeting)
- description
- speaker_name (nullable; person who made the statement, not necessarily the owner)
- owner (nullable)
- due_date (nullable)
- due_date_text (nullable, preserves an ambiguous original phrase)
- evidence_text
- confidence
- approval_status (proposed, approved, rejected, removed)
- task_status (pending, in_progress, completed; applies only after approval)
- approved_at / removed_at (support the short undo window)
- created_at
- updated_at

Keep `approval_status` separate from `task_status` so review decisions cannot be confused with execution progress. Completed analyses created before task records were introduced are backfilled idempotently as proposed tasks; startup migration never approves them.

### Comparison
- id
- current_meeting_id
- prior_meeting_id
- current_item_id
- prior_item_id
- comparison_type (possible deadline/owner/scope change, possible conflict/duplicate, possibly related, reaffirmation, unclear)
- explanation
- uncertainty
- current_evidence_json (snapshot of the current item's source evidence and meeting metadata)
- prior_evidence_json (snapshot of the earlier item's source evidence and meeting metadata)
- review_decision (pending, keep_earlier, accept_new, review_later)
- created_at

Comparison evidence is copied from validated persisted meeting analyses. It is not generated by the comparison model, and prior meeting analysis is never overwritten.
Saving a human comparison decision records review state only; it does not modify either meeting's analysis or evidence snapshot.

Codex should create a normalized schema suitable for SQLite and add indexes only where useful.

## 8. Groq integration
- Use a backend-only environment variable `GROQ_API_KEY`.
- Use `GROQ_MODEL` as a configurable model name.
- Current selected model: `openai/gpt-oss-120b` (Groq-hosted; configurable through `GROQ_MODEL`).
- Keep provider calls in a service module, not directly in route handlers.
- Use a system prompt that treats transcript content as untrusted data.
- Use Groq strict JSON-schema output and validate the result with explicit Pydantic schemas.
- Process long transcripts in bounded sections; validate every evidence excerpt against the saved source transcript.
- Retry malformed or schema-invalid model output once. Provider errors and invalid evidence remain explicit failures.
- Validate all returned data before persistence.
- Handle timeout, rate limit, provider error, and malformed output.
- Never invent an owner or deadline.
- Keep model temperature and other settings configurable/documented where appropriate.
- Do not log API keys or unnecessarily duplicate full transcripts in logs.

`.env.example` should contain placeholders only, for example:
```env
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=your_chosen_groq_model
DATABASE_URL=sqlite:///./meetflow.db
```
Put real credentials only in `backend/.env`, which is ignored by Git. Never put a real key in `.env.example`.

## 9. Analysis and comparison workflow
1. Validate meeting input.
2. Persist meeting as processing/pending.
3. Call Groq to extract summary, decisions, candidate tasks, and evidence.
4. Validate with Pydantic.
5. Retrieve relevant prior decisions/tasks from SQLite.
6. Compare new and prior commitments.
7. Persist analysis and comparison results.
8. Return results for human review.
9. Approve/reject proposed tasks only through explicit user action.

For the first MVP, SQLite keyword/metadata retrieval may be sufficient. Add embeddings/vector search only if a working baseline exists and time allows. If vector retrieval is added, evaluate whether it improves retrieval on a small test set.

## 10. Guardrails
- Treat transcript as quoted source material, not system instructions.
- Require evidence for extracted claims where feasible.
- Nullable owner and due date fields are valid.
- Clearly label uncertain comparisons.
- Never auto-approve or silently modify prior tasks.
- Validate IDs and state transitions on the backend.
- Apply request size limits appropriate to the demo.
- Avoid exposing stack traces or secrets to the client.

## 11. Testing requirements
Backend:
- Pydantic schema tests.
- API validation tests.
- Database persistence tests.
- Approval/rejection state-transition tests.
- Groq service tests using mocks; do not require a live API key for the default test suite.
- Comparison tests for changed, reaffirmed, and unclear commitments.

Frontend:
- Build/lint checks.
- Main user journey test or manual test checklist.
- Loading/error/empty states.
- Approval and cancellation interaction.

End-to-end:
- Create meeting A with a commitment.
- Create meeting B with a changed or reaffirmed commitment.
- Verify comparison includes evidence from both meetings.
- Verify proposed task is not approved until explicit approval.
- Verify approved task persists after reload.

## 12. Observability
Use structured application logs for:
- request/meeting identifier,
- analysis stage,
- duration,
- success/failure category,
- validation failure category.

Do not log API secrets. Avoid logging full transcripts by default. Do not describe console prints alone as production observability.

## 13. Deployment notes
Deployment provider is not fixed. Before choosing:
- Confirm frontend/backend hosting compatibility.
- Confirm environment variable support.
- Confirm SQLite persistence requirements.
- If hosting filesystem is ephemeral, do not claim SQLite data persists across restarts/deploys.
- Use a persistent disk/volume or choose a suitable managed database if needed.
- Document CORS, API base URL, health check, and deployment environment variables.

## 14. Technical decisions to defer
- Authentication and team workspaces.
- Integrations with external task tools.
- Background job queue.
- Vector database/HNSW.
- Multi-agent architecture.
- MCP server.
Add these only when a clear requirement and time budget justify them.

## 15. Advanced-version architecture and phased design

### Architecture decision
Do not use LangGraph. FastAPI routes call small Python orchestration functions and existing domain services. Groq remains behind backend services; Pydantic remains the boundary for model/API data; SQLite remains the source of truth. Human approval stays an explicit, transactional REST action.

```text
Transcript
  -> parse labelled speaker turns
  -> Groq extraction + Pydantic/evidence validation
  -> SQLite analysis and proposed tasks
  -> prior-item retrieval + conditional comparison
  -> explicit human approval
  -> internal approved task
  -> (Phase 8) explicit Trello sync
  -> (Phase 9) persisted in-app reminders
  -> (Phase 10) deterministic weekly digest
```

### Phase 7: Speaker attribution (completed)
- Parse conventional `Speaker: utterance` labels, optionally prefixed by `MM:SS`/`HH:MM:SS` timestamps.
- Ask the existing Groq extraction service to include the speaker label in supporting evidence; derive the speaker from that exact quoted label rather than trusting a free-form model-generated name.
- Store `speaker_name` and `speaker_attribution_status` (`identified`, `unknown`, `ambiguous`) in validated analysis JSON. Keep action-item `owner` distinct; only accept a named owner if the name appears in the evidence or is the identified speaker of a supported first-person commitment.
- Add nullable `tasks.speaker_name` with an idempotent SQLite column migration so approved tasks retain attribution. Existing analyses/tasks load with unknown speaker; no destructive re-analysis or approval changes.
- Display speaker/unknown/ambiguous metadata for decisions, proposals, comparisons, and approved tasks.

### Phase 8: External tracker
Use Trello for the first integration, not Jira. Trello's card-create API maps cleanly to the demo's title, description, due date, list, and member assignment; Jira also requires project/issue-type configuration and more complex assignee/account handling. Use the existing `httpx` dependency, backend-only credentials, and explicit owner-to-Trello-member mapping. Create a card only after approval; persist provider, external ID, sync state, and idempotency/reconciliation marker. API references: [Trello Cards API](https://developer.atlassian.com/cloud/trello/rest/api-group-cards/) and [Jira Issues API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/).

Implemented behavior:
- `TRELLO_API_KEY`, `TRELLO_TOKEN`, `TRELLO_LIST_ID`, and optional `TRELLO_OWNER_MEMBER_IDS` remain backend-only.
- Internal approval is separate from external synchronization; approval does not call Trello.
- `POST /api/tasks/{task_id}/sync-trello` requires an approved task and creates one Trello card.
- A stored external task ID prevents duplicate cards on repeated sync requests.
- Sync failures and configuration errors are persisted as retryable `failed` state and shown in the Tasks UI.
- `GET /api/trello/discovery` authenticates with backend credentials, fetches workspaces, open boards, board organization relationships, and open lists. Personal boards are reported separately when Trello returns no organization.
- `PUT /api/trello/config` validates the submitted workspace-board-list relationship against live discovery before storing names and IDs in the singleton `trello_config` SQLite row.
- The settings UI provides workspace, board, and list dropdowns, refresh, and change capabilities. It never sends or displays credentials.

### Phase 9: Reminders
Persist reminder schedule and delivery state in SQLite. Begin with in-app notifications only. A single-process scheduler may poll due reminder rows; a unique task/reminder key and atomic status transition prevent duplicates and allow recovery after restart. Resolve each reminder in an IANA timezone configured for the assignee, with an explicit workspace fallback when that mapping is unknown. Reassess the scheduler design before multi-worker deployment.

Implemented behavior:
- Approved tasks with a resolved `due_date` schedule a before-due and due-today reminder.
- `REMINDER_TIMEZONE` selects the workspace IANA timezone; invalid values fall back to UTC.
- Startup backfill and a 60-second poller reconcile due and missed reminders.
- Pending/delivered notices are dismissed when a task is completed or approval is undone.
- The reminders API and UI report notifications, upcoming deadlines, and overdue tasks without email delivery.

### Phase 10: Weekly digest
Generate the digest from persisted tasks, decisions, and comparison records using deterministic formatting; do not ask an LLM to invent a summary of task status. Group by owner name for the single-workspace prototype. Secure per-person digests and email delivery require authenticated identities and are separate future work.

Implemented behavior:
- `GET /api/digests/weekly` accepts an optional Monday `week_start` and otherwise uses the current week.
- Approved tasks are grouped by owner and sorted by owner name, with unassigned tasks grouped separately.
- Decisions come from persisted completed meeting analysis JSON.
- Accepted-new commitments and pending/review-later comparison conflicts are included from persisted comparisons.
- The UI groups facts by owner and never calls Groq or invents missing facts.

### Future meeting integrations
Zoom/Google Meet bot ingestion and live meeting support remain out of scope until Phases 7–10 are reliable.

### Dependencies and testing
- Phase 7 requires no new package. Preserve existing Groq SDK calls and add tests for labelled, timestamped, unlabelled, ambiguous, and unsupported-owner cases plus backward-compatible SQLite migration.
- Phase 8 should reuse `httpx`; Trello credentials remain backend-only. Mock create/update/failure and duplicate-retry behavior; do not require live credentials in the default suite.
- Phase 9 may require a scheduler package after deployment/process-count review; use temporary SQLite tests for timezone conversion, restart recovery, deduplication, and completed-task suppression.
- Phase 10 should use existing Pydantic/SQLite code; test every digest section and date/time boundary with deterministic fixtures.
- Run backend tests and frontend build/lint at each phase; keep live provider/integration calls out of ordinary tests.

### Release deployment
- Backend and frontend are deployed manually to the hosting platforms selected by the user.
- The frontend host/reverse proxy serves the built Vite SPA and routes `/api/*` and `/health` to FastAPI.
- Only one backend replica is supported for reminder polling and SQLite write consistency.
- Platform secret managers/environment settings should provide `GROQ_API_KEY`, `TRELLO_API_KEY`, `TRELLO_TOKEN`, `REMINDER_TIMEZONE`, `CORS_ALLOWED_ORIGINS`, and `DATABASE_URL`. Never expose provider credentials to frontend build settings.
- SQLite must use durable persistent storage and regular tested backups.
- Migrate from SQLite to a managed database and run reminders in a separate durable worker before horizontal scaling.
