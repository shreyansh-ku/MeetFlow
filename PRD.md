# MeetFlow — Product Requirements Document (PRD)

## 1. Overview
MeetFlow turns meeting transcripts into accountable, reviewable action. It extracts decisions and proposed tasks, checks them against prior meeting history, and gives users control over what becomes an approved task.

**Audience:** Corporate teams  
**Primary value:** Reduce lost commitments and make changes to decisions visible and traceable.

## 2. Problem statement
Teams discuss decisions and commitments in meetings, but the outcomes are often buried in transcripts or notes. Owners and deadlines can be unclear, and later meetings may revise earlier commitments without anyone noticing. MeetFlow helps surface these outcomes and their history.

## 3. Goals
- Reduce manual effort required to identify meeting outcomes.
- Extract decisions and action items in a consistent structure.
- Preserve evidence and uncertainty.
- Highlight possible changes to previous commitments.
- Keep humans in control of task approval.
- Provide a simple way to track approved tasks.

## 4. Non-goals for MVP
- Recording or transcribing live meetings.
- Joining video calls as a bot.
- Automatically assigning work or sending notifications.
- Integrations with Slack, Teams, Jira, Asana, Notion, or calendars.
- Autonomous modification of previous commitments.
- Complex enterprise permissions or analytics.

## 5. Primary user
A member of a corporate team who attends meetings, reviews outcomes, and needs to track decisions and follow-up work.

## 6. Main user stories
1. As a user, I can create a meeting and paste its transcript.
2. As a user, I can see a concise summary of the meeting.
3. As a user, I can see decisions extracted from the transcript.
4. As a user, I can review proposed action items with owners and deadlines when explicitly stated.
5. As a user, I can see the transcript evidence supporting an extracted item.
6. As a user, I can identify missing or uncertain owner/deadline information.
7. As a user, I can compare a new commitment with relevant earlier commitments.
8. As a user, I can review possible changes or conflicts before acting on them.
9. As a user, I can edit, remove, approve, or cancel proposed tasks.
10. As a user, I can view approved tasks and update their status.

## 7. Functional requirements

### FR-1: Meeting creation
- Accept meeting title, optional date, and transcript text.
- Reject or clearly explain an empty transcript.
- Persist the meeting record.

### FR-2: Transcript analysis
- Use Groq from the backend.
- Generate a summary, decisions, and candidate action items.
- Use structured output validated by Pydantic.
- Preserve uncertainty; do not invent facts.
- Provide graceful error states for provider or parsing failures.

### FR-3: Action item extraction
Each candidate action item should support:
- Description.
- Owner (nullable/unknown if not stated).
- Speaker (nullable; the person who said the supporting statement, distinct from the assignee).
- Due date (nullable/unknown if not stated).
- Evidence excerpt or source reference.
- Confidence/uncertainty information where practical.
- Review status (proposed, approved, rejected).

### FR-4: Decision extraction
Each decision should support:
- Decision text.
- Speaker attribution when a labelled transcript line supports it; otherwise show unknown or ambiguous.
- Evidence excerpt/source reference.
- Meeting association.
- Optional status or relationship to a prior decision.

### FR-5: Historical comparison
- Retrieve relevant earlier decisions/action items from saved meetings.
- Compare new statements with prior commitments.
- Flag possible changes, conflicts, or reaffirmations.
- Show both earlier and current evidence.
- Do not silently rewrite old records.
- If evidence is insufficient, say so rather than guessing.

### FR-6: Human review and approval
- User can edit or remove proposed tasks.
- User must explicitly approve before a proposed task becomes an approved task.
- Cancellation or rejection must not create an approved task.
- Persist the approval decision.

### FR-7: Task tracking
- Show approved tasks.
- Show available owner, due date, source meeting, and status.
- Allow status updates (e.g. pending, in progress, completed).
- Keep the task linked to its source meeting.

### FR-8: Error handling
- Handle empty/invalid input, Groq failures, timeouts, malformed output, and database errors.
- Show understandable errors and allow retry where appropriate.
- Never present a failed model response as a successful analysis.

### FR-9: Speaker attribution (Phase 7)
- Recognize speaker labels in pasted transcripts, including optional timestamps.
- Associate decisions and action items with a speaker only when the supporting evidence includes a recognized label.
- Keep utterance speaker separate from task owner. Resolve a first-person task owner to the speaker only when the labelled evidence supports that commitment.
- Represent missing and multi-speaker evidence as unknown/ambiguous; never guess a speaker.
- Preserve the exact supporting quote and remain compatible with existing saved analyses.

### FR-10: External task tracking (Phase 8)
- After explicit approval only, allow the user to create an external task in the selected tracker.
- Include task title/description, mapped owner, due date, and source meeting.
- Persist provider, external task ID, synchronization status, and safe retry information.
- Prevent duplicate external tasks on retries and display provider failures without changing local approval state.
- Implemented for Trello: approved tasks expose an explicit sync action, owners are assigned only through exact backend-configured name/member mapping, and successful retries are prevented by the stored card ID.
- Trello Settings discovers workspaces, boards, and lists and persists the selected workspace-board-list destination in SQLite for reuse.

### FR-11: Deadline reminders (Phase 9)
- Schedule and persist reminders for approved, incomplete tasks with known deadlines.
- Show upcoming, due, overdue, and completed states using the task's configured IANA timezone.
- Prevent duplicate notifications and recover scheduled reminders after an application restart.
- Start with in-app notifications; email or other delivery channels require a separate decision.
- Implemented with persisted SQLite schedules, IANA timezone support, restart reconciliation, duplicate keys, and completion/undo suppression.

### FR-12: Weekly digest (Phase 10)
- Produce an in-app weekly digest grouped by task owner, including assigned/completed/pending tasks, upcoming deadlines, overdue tasks, decisions, changed commitments, and unresolved comparisons.
- Build digest facts from persisted records; do not invent facts or silently resolve conflicts.
- Treat owner-name grouping as a prototype until authenticated person identities exist. Evaluate email separately.
- Implemented as a deterministic in-app Monday–Sunday digest grouped by owner, sourced only from persisted tasks, decisions, and comparisons.

## 8. Suggested screens
Visual appearance must follow the user's separate `Design.md` and supplied GitHub reference.

- Dashboard / Overview.
- Meetings list.
- New meeting / transcript input.
- Meeting analysis/detail.
- Review and approval.
- Action items / task tracking.
- Decision history or comparison view, if needed for a clear workflow.

## 9. Acceptance criteria
The MVP is acceptable when:
- A user can create a meeting with a transcript.
- A successful Groq request produces schema-valid analysis.
- Summary, decisions, and action items are displayed.
- Missing owner/deadline fields are not fabricated.
- Evidence is displayed for extracted items.
- A second meeting can be compared against earlier persisted meeting data.
- A possible change is shown with both sides' evidence.
- Proposed tasks remain unapproved until the user explicitly approves them.
- Approved tasks persist and can be viewed/updated.
- Core error cases produce understandable feedback.
- The application can be run locally using documented commands.

## 10. Evaluation scenarios
Build repeatable tests for at least:
1. Explicit owner and deadline.
2. Missing owner.
3. Missing deadline.
4. Multiple decisions in one transcript.
5. New deadline differs from an earlier commitment.
6. New meeting reaffirms an earlier commitment.
7. Discussion contains no actionable task.
8. Empty transcript.
9. Malformed LLM response.
10. User cancels or rejects proposed tasks.

Record actual outcomes. Do not invent accuracy scores or claim evaluation success without running tests.

## 11. Success measures
For the hackathon MVP, demonstrate:
- End-to-end meeting-to-approved-task workflow.
- Correct handling of missing information.
- Traceable comparison with earlier meeting history.
- Human approval before task creation.
- Repeatable evaluation cases and documented results.

Do not claim production-grade enterprise readiness based on a hackathon prototype.

## 12. Advanced-version scope
- Phase 7: evidence-backed speaker attribution.
- Phase 8: one external task tracker, recommended in the TRD.
- Phase 9: persisted, timezone-aware in-app deadline reminders.
- Phase 10: weekly in-app digests.
- Future only: Zoom/Google Meet ingestion or live meeting integration, after the advanced workflow is reliable.

## 13. Release preparation
- The user will deploy the backend and frontend manually to their chosen hosting platforms.
- Backend secrets remain outside source control and frontend assets.
- SQLite data must use persistent storage and receive regular backups.
- Single-process scheduling is acceptable for a demo or low-scale VM deployment; horizontal scaling requires moving reminders to a durable external worker and replacing SQLite with a managed database.

The advanced version continues to use the current FastAPI service workflow. LangGraph, multi-agent orchestration, vector infrastructure, and live meeting integrations are not part of this plan.
