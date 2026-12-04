# MeetFlow — Architecture & Engineering Walkthrough
> **Target Audience:** Software Development Engineers (SDEs), AI Engineers, Technical Interviewers, and Architecture Reviewers.

---

## 1. Executive Summary & Problem Statement

### What is MeetFlow?
**MeetFlow** is an evidence-first meeting intelligence and task execution engine. It converts raw meeting transcripts into structured decisions, summaries, and action items with verifiable transcript evidence, checks for contradictions against historical decisions, and requires human-in-the-loop approval before executing or syncing tasks externally (e.g., to Trello).

### The Real Problem MeetFlow Solves
Most AI meeting summary tools suffer from:
1. **Silent Hallucinations:** Making up dates, owners, or decisions when transcripts are vague or conversational.
2. **Lack of Organizational Memory:** Every meeting is treated as an isolated event; contradictory decisions or changed deadlines from prior meetings are missed.
3. **Premature Autonomous Execution:** Automatically creating Jira/Trello tickets based on tentative conversational banter without an explicit human approval gate.
4. **Over-engineered AI Agent Stacks:** Excessive framework bloat (heavy agent frameworks, multiple uncoordinated LLM hops, fragile vector store dependencies) that are slow, costly, and hard to debug.

---

## 2. System Architecture & Information Flow

```text
       Raw Transcript (Text with Speaker Labels)
                          │
                          ▼
        ┌──────────────────────────────────┐
        │  Groq LLM (openai/gpt-oss-120b)  │ ── Structured Output + Evidence Quote Extraction
        └──────────────────────────────────┘
                          │
                          ▼
        ┌──────────────────────────────────┐
        │     Pydantic Validation Layer    │ ── Validates exact quote substrings & constraints
        └──────────────────────────────────┘    (Rejects/retries if quotes don't exist in source)
                          │
                          ▼
        ┌──────────────────────────────────┐
        │ Deterministic Deadline Resolver  │ ── Translates "this Friday", "EOD" into concrete dates
        └──────────────────────────────────┘    using meeting date & workspace timezone (Zero-LLM)
                          │
                          ▼
        ┌────────────────────────────────────────────────────────┐
        │ Decision Memory & Historical Conflict Engine           │
        │ - Local Embeddings: sentence-transformers/MiniLM       │
        │ - Project-Scoped Cosine Search + Token-Overlap Fallback│
        │ - Pairwise Groq Conflict Classification                │
        └────────────────────────────────────────────────────────┘
                          │
                          ▼
        ┌──────────────────────────────────┐
        │  SQLite Relational Persistence   │ ── Immutable evidence snapshots & auditable states
        └──────────────────────────────────┘
                          │
                          ▼
        ┌──────────────────────────────────┐
        │   Human-in-the-Loop Review Gate  │ ── Explicit Approve / Reject / 10s Undo
        └──────────────────────────────────┘
                          │
                          ▼ (Only Approved Tasks)
        ┌──────────────────────────────────┐
        │  External Sync & Notifications   │
        │  - Trello API (Deduplicated)     │
        │  - In-App Timezone Reminders     │
        │  - Weekly In-App Digests         │
        └──────────────────────────────────┘
```

---

## 3. Tech Stack Breakdown & Engineering Justifications ("Why This Tech?")

| Component / Layer | Technology Chosen | Alternatives Considered | Why We Chose It (Engineering Trade-offs) |
|---|---|---|---|
| **Backend Framework** | **Python 3.12 + FastAPI** | Django, Flask, Express/Node.js | • Native async support for high throughput.<br>• First-class typing and direct integration with Pydantic for LLM JSON validation.<br>• Minimalist overhead compared to Django; much faster and stricter schema validation than Flask. |
| **Package & Env Manager** | **uv** (Astral) | Poetry, pipenv, conda | • Extremely fast dependency resolution and execution (~10-100x faster than pip/Poetry).<br>• Zero-friction virtual environment handling for reproducible test/eval suites. |
| **Data Validation** | **Pydantic v2** | Marshmallow, jsonschema | • Performance (Rust core in v2).<br>• Enforces strict JSON schemas for LLM structured generation.<br>• Allows custom field validators for verifying that extracted text snippets actually exist in the transcript. |
| **LLM Provider & Model** | **Groq SDK** + `openai/gpt-oss-120b` | OpenAI API, Anthropic Claude, Local vLLM | • **Ultra-low latency inference:** Critical for interactive meeting analysis and multi-pair conflict detection.<br>• Strict structured output support guaranteed by the provider schema mode.<br>• Cost-efficient high-parameter open-weights model. |
| **Orchestration Layer** | **Pure Python Services (No LangGraph / LangChain)** | LangGraph, LangChain, CrewAI, AutoGen | • **No Black-Box Abstractions:** Frameworks like LangChain/LangGraph add brittle abstraction layers, hidden prompt chains, and difficult debugging paths.<br>• Pure Python functions with standard FastAPI routes and explicit SQL transactions provide 100% deterministic, inspectable control flow. |
| **Decision Memory (Embeddings)** | **`all-MiniLM-L6-v2` (Local via PyTorch/sentence-transformers)** | OpenAI `text-embedding-3-small`, Pinecone, Weaviate | • **Zero API Cost & Offline Resilience:** Small footprint (80MB), fast CPU inference (~15ms per text).<br>• Eliminates external vector DB network latency and pricing.<br>• Stored directly as float32 binary blobs in SQLite with cosine similarity computation in Python.<br>• Includes deterministic token-overlap fallback if model loading fails. |
| **Database** | **SQLite** (WAL mode) | PostgreSQL, MongoDB | • Zero-maintenance, single-file relational database ideal for local evaluation, desktop installations, and single-tenant deployments.<br>• Full ACID transactions and relational foreign keys for audit trails.<br>• Upgradable to PostgreSQL without altering repository interfaces when horizontal scaling is needed. |
| **Frontend** | **React + Vite** | Next.js, Remix | • Client-side Single Page Application (SPA) gives lightning-fast interactions without server-side rendering (SSR) overhead.<br>• Vite provides instant HMR and rapid builds. |
| **Styling & UI Components** | **Tailwind CSS + Lucide React** | Material UI, Ant Design, Chakra | • Design fidelity: Built strictly following custom design tokens without bloated runtime CSS-in-JS libraries.<br>• High-density information display suited for executive dashboards and evidence comparison tables. |
| **Task Management Sync** | **Trello REST API via `httpx`** | Jira, Asana, Linear | • Predictable board/list/card hierarchy matching meeting action items.<br>• Exact owner-to-member mapping logic preventing unintended task assignment.<br>• Built with idempotency checks to prevent duplicate cards during retries. |

---

## 4. Key Engineering Highlights & AI Patterns

### 1. Zero-Hallucination Evidence Enforcement
- **Constraint:** An LLM must never invent dates, assignees, or decisions.
- **Implementation:**
  - The model is instructed to return exact transcript substrings as `source_quote`.
  - Pydantic custom validators verify that every quote actually exists within the original transcript text. If invalid, the response fails validation and triggers an explicit retry.
  - If a speaker or deadline is not explicitly mentioned, the schema enforces `null` / `unknown`.

### 2. Hybrid Deterministic & AI Pipeline
- **Don't use LLMs for arithmetic or date math:**
  - LLMs frequently hallucinate calendar dates when parsing "next Tuesday" or "end of week".
  - **MeetFlow's approach:** Groq extracts the literal phrase (`"this Friday"`). A pure, deterministic Python date-resolver calculates the exact ISO date based on the meeting's timestamp and the workspace's IANA timezone.

### 3. Historical Conflict & Supersession Detection
- **Multi-Meeting Context:** When a new decision is recorded (e.g., *"We will use PostgreSQL"*), MeetFlow searches past decisions in that project space.
- **Search:** Local vector similarity + token overlap retrieves top candidate decisions.
- **Pairwise Classification:** A batched Groq call classifies the relationship: `contradicts`, `supersedes`, `reaffirms`, or `unrelated`.
- **Auditable Resolution:** Conflicting decisions are surfaced to the user with choices (`keep_old`, `replace`, `mark_exception`). Every change produces an immutable audit log.

### 4. Human-in-the-Loop Approval Gate
- Extracted tasks are stored as **Proposed Tasks**.
- They **never** become active or sync to Trello until a human explicitly clicks Approve.
- Includes a 10-second undo window for both task approvals and removals.
- Decouples **Approval State** (`proposed`, `approved`, `rejected`, `removed`) from **Execution Status** (`pending`, `in_progress`, `completed`).

### 5. Rigorous Evaluation Harness
- Includes an automated evaluation suite (`backend/eval/run.py`) running against 15 synthetic, labelled meeting transcripts and 8 conflict pairs.
- Measures precision, recall, F1, owner accuracy, and zero-hallucination rate against strict ground truth.

---

## 5. Potential SDE / AI Engineer Discussion Points (FAQ)

### Q: Why didn't you use LangChain or LangGraph?
> *"LangGraph and LangChain are useful for open-ended autonomous agent exploration, but for a production-grade enterprise tool requiring strict compliance and auditability, they introduce unnecessary abstractions, debugging difficulty, and hidden token costs. By using pure FastAPI, Pydantic, and SQLite, every state transition is an explicit database transaction with transparent control flow."*

### Q: How do you prevent hallucinated task owners?
> *"We separate speaker attribution from task assignment. The transcript parser looks for conversational speaker labels (`Alice: ...`), and the model must cite the speaker-labelled excerpt as evidence. Furthermore, if a task says 'I will do this', the engine only attributes it to the speaker if the evidence proves that identity."*

### Q: How does local embedding retrieval scale in SQLite?
> *"For a typical team or project scope (thousands of decisions), vector retrieval via local `all-MiniLM-L6-v2` embeddings in Python takes less than 20ms across candidate sets. Candidate sets are pre-filtered by `project_id` and active status via standard SQLite indexing before cosine similarity is computed."*

---

*File generated for technical interviews, engineering reviews, and portfolio architecture presentations.*
