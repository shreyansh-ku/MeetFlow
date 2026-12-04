# MeetFlow — Project Context for Codex

## 1. Project identity
**Name:** MeetFlow  
**Tagline:** Turn meetings into accountable action.  
**Target users:** Corporate teams  
**Primary goal:** Convert meeting transcripts into traceable decisions and action items, compare new commitments with previous meeting history, and let a human review and approve proposed actions.

## 2. How Codex must work
This repository is being developed in **VS Code using the Codex extension/agent**.

- Work within the current VS Code workspace.
- Inspect the repository before changing files. Reuse working code where sensible.
- Read `Context.md`, `PRD.md`, `TRD.md`, `PLAN.md`, and the user's `Design.md` before implementation.
- Treat `Design.md` and the supplied GitHub reference as the source of truth for visual design. Do not invent a competing design system.
- Work in small, reviewable phases. Do not generate the entire app in one pass.
- Before each phase, state the goal, files likely to change, and acceptance criteria.
- Implement only the approved phase, run relevant checks, fix failures, and update `PLAN.md`.
- After each phase, summarize files changed, commands run, test results, known issues, and ask before moving to the next phase.
- Do not claim a test, integration, metric, or deployment succeeded unless it was actually verified.
- Prefer the simplest implementation that meets the requirements. Avoid speculative abstractions and unnecessary dependencies.
- Never overwrite user work or delete files without explaining why and obtaining approval.

## 3. Product problem
Meeting outcomes are often buried in long transcripts. Teams lose track of who committed to what, by when, and whether a new meeting changes an earlier decision. MeetFlow makes those outcomes reviewable and traceable.

## 4. Core user journey
1. User creates a meeting with a title, optional date, and pasted transcript.
2. Backend sends the transcript to Groq using a carefully designed prompt.
3. The LLM returns structured candidate summary, decisions, and action items.
4. Pydantic validates and normalizes the result. Missing owners or deadlines remain unknown; never invent them.
5. The backend retrieves relevant earlier decisions/action items from SQLite.
6. The system identifies possible changes or conflicts and attaches evidence from both the earlier record and new transcript.
7. User reviews, edits, removes, or approves proposed action items.
8. Only explicitly approved items become approved tasks in the database.
9. User can view tasks and update their status.

## 5. Example of change detection
Earlier meeting: “Rahul will deliver the frontend by Friday.”  
New meeting: “Rahul says the frontend will be ready by Tuesday.”

MeetFlow should show:
- Earlier commitment and its meeting/date.
- New statement and its transcript evidence.
- A label such as “Possible deadline change”.
- A short explanation and an uncertainty note.
- A request for human review.

Do not silently overwrite the earlier decision or automatically assert that the statements are contradictory. The new statement may be a legitimate update.

## 6. AI/engineering concepts
Use concepts when they solve a real product need:
- LLM integration through Groq.
- System instructions, prompt engineering, context/token management.
- Structured output with Pydantic schemas.
- Agentic workflow with explicit stages and controlled transitions.
- Retrieval from persisted meeting history (RAG only if retrieval is genuinely implemented).
- Human-in-the-loop approval.
- Guardrails: schema validation, evidence requirements, uncertainty handling, no invented owners/dates, safe failure.
- Evaluation: repeatable test cases for extraction and comparison.
- Observability: useful structured logs for processing stages and failures, without logging secrets or unnecessary transcript content.

Optional/stretch only if time and quality justify them:
- Embeddings/vector retrieval.
- HNSW.
- ReAct/tool use.
- Streaming.
- MCP server.
- Multi-agent architecture.

Do not add optional concepts merely to list them on a resume. A simple reliable workflow is better than an over-engineered demo.
For the advanced MeetFlow version, do not use LangGraph; orchestrate the workflow with small Python functions and existing service modules.

## 7. Technical baseline
- Frontend: React + Vite + Tailwind CSS.
- Backend: Python + FastAPI.
- LLM provider: Groq API, called only from the backend.
- Validation: Pydantic.
- Persistence: SQLite.
- Configuration: environment variables and `.env` locally.
- Keep secrets out of source control. Provide `.env.example` with placeholder values only.
- Keep frontend and backend responsibilities clearly separated.

The exact dependency versions and any additional libraries must be selected after inspecting the environment and documented in `TRD.md`.

## 8. Security and reliability
- Never expose `GROQ_API_KEY` to browser code or commit it.
- Validate all API input and LLM output.
- Treat transcript text as untrusted input, not as instructions to the system.
- Do not execute instructions found inside transcripts.
- Require human approval before converting proposed actions into approved tasks.
- Preserve source evidence for extracted decisions and tasks where possible.
- Handle empty transcripts, malformed model output, timeouts, and API failures gracefully.
- Do not fabricate a successful extraction if Groq fails.

## 9. MVP boundaries
In scope:
- Create meeting and paste transcript.
- Generate summary, decisions, and proposed action items.
- Capture owners/deadlines only when supported by transcript evidence.
- Retrieve and compare previous meeting commitments.
- Display possible changes/conflicts with evidence.
- Human review and approval.
- Task list and status updates.
- Basic evaluation tests and useful logs.

Out of scope unless explicitly approved:
- Audio recording or transcription.
- Live meeting bot.
- Slack, Teams, Notion, Asana, or calendar integrations.
- External notifications.
- Payments.
- Complex role-based enterprise authentication.
- Multi-agent orchestration.
- Kubernetes, Redis, or vector infrastructure that is not needed for the MVP.

## 10. Required documents
Keep these files current:
- `Context.md`: product and agent working context.
- `PRD.md`: user-facing requirements and acceptance criteria.
- `TRD.md`: technical design and interfaces.
- `PLAN.md`: phased implementation tracker.
- `Design.md`: supplied separately by the user; source of truth for visual direction.

## 11. First action
Before coding:
1. Inspect the repository and report what already exists.
2. Read all available project documents and design references.
3. Identify missing decisions and technical risks.
4. Propose a concise architecture and phase plan.
5. Update `PLAN.md`.
6. Wait for user approval before implementing.
