# CareerPilot AI

> An AI-powered career copilot that turns a resume and a few job preferences into explainable, reviewable job matches.

CareerPilot AI is a full-stack application for personalized job discovery. It parses and verifies a candidate's resume, searches multiple job sources, analyzes job descriptions, ranks roles against the candidate profile, and explains why each role is a match. A human review step keeps the candidate in control: users can approve results or refine the search and run another iteration.

## Live links

- **AWS deployment:** [https://ai-careerpilot.duckdns.org](https://ai-careerpilot.duckdns.org): press **Try the live demo** to use it without an account (a private demo account with a sample resume, deleted after 24 hours)
- **Working demo video:** [Watch the demo](https://drive.google.com/drive/folders/1elkRcHBnzwvFR42Pb4jnlZGSO2hOlEZ0?usp=drive_link)

## Why this project stands out

- **Agentic workflow:** LangGraph coordinates role expansion, job search, job-description analysis, matching, and human review; each match is explained on demand with quotes from the resume that the code checks.
- **A real agent, not a fixed pipeline:** A tool-calling planner probes the job boards before committing to a search plan, and a reflection step loops back to broaden the search when the results are thin. Every decision is shown to the user.
- **Conversational:** Users describe what they want in their own words ("backend roles in Bangalore or remote, at least 12 LPA, no sales"); the assistant asks only for what's missing and fills the rest from the resume.
- **Human-in-the-loop by design:** The workflow pauses before final approval; refinements in plain language ("add Pune", "only remote") either re-plan the search or just re-rank.
- **Practical AI product engineering:** Resume parsing, structured profile storage, streaming progress updates, caching, guardrails, authentication, and deployment are connected into one usable flow.
- **Resilient integrations:** Adzuna, RemoteOK and a daily-refreshed index of company careers boards are searched concurrently through MCP tools; individual source failures do not discard the rest of the search.
- **Production-minded delivery:** PostgreSQL migrations, Redis-backed caching, rate limiting, Playwright E2E coverage, and CI-gated EC2 deployment are included.

## Product flow

```mermaid
flowchart LR
    T[Try the live demo] --> D
    A[Create account or sign in] --> B[Upload PDF resume]
    B --> C[Parse and verify profile]
    C --> D[Describe the job in your own words]
    D -->|Something missing| Q[Assistant asks a follow-up]
    Q --> D
    D --> E[Agent plans, searches, reflects, ranks]
    E --> F[Review matches and how the agent searched]
    F --> G{Candidate decision}
    G -->|Approve| H[Start applying]
    G -->|"'add Pune', 'only remote'"| E
    G -->|"'at least 15 LPA'"| R[Re-rank the same jobs]
    R --> F
```

## Architecture

```mermaid
flowchart TB
    User[Candidate] --> UI[React + TypeScript + Vite]
    UI --> API[FastAPI REST API]
    API --> Auth[JWT authentication]
    API --> Profile[Resume parser and verifier]
    API --> Intent[Request interpreter]
    Intent --> Graph[LangGraph orchestration]

    Profile --> DB[(PostgreSQL)]
    Graph --> Planner[Planner agent: tool calls]
    Planner -->|probe_search| MCP
    Planner --> Search[Concurrent job search]
    Search --> MCP[MCP job-board server]
    MCP --> Adzuna[Adzuna]
    MCP --> RemoteOK[RemoteOK]
    MCP --> Index[(Company job index)]
    Ingest[Daily ingestion] -->|Greenhouse, Lever, Ashby APIs| Index
    Search --> Analysis[Job description analysis]
    Analysis --> Cache[(Upstash Redis cache)]
    Analysis --> Matching[Profile matching and ranking]
    Matching --> Reflect{Reflection}
    Reflect -->|Too few strong matches| Planner
    Reflect --> HITL[Human review checkpoint]
    HITL --> UI
    UI -->|Card opened| Explain[Grounded explanation, streamed and cached]

    API --> DB
    Graph --> Checkpoint[(PostgreSQL LangGraph checkpoints)]
```

## LangGraph workflow

```mermaid
flowchart LR
    P[Planner agent] --> J[Job search]
    J --> A[JD analysis]
    A --> M[Matching and ranking]
    M --> R{Reflect}
    R -->|Fewer than 4 strong matches, at most 2 times| B[Broaden: re-plan with the results]
    B --> J
    R -->|Enough| H[Human review interrupt]
    H -->|Approve| End((End))
    H -->|What or where to search changed| P
    H -->|Pay, remote first or your ratings changed| M
```

**Refining in plain language.** "More remote roles, no fintech, higher pay" goes to a Groq tool call with two tools: `update_search` (a typed change: places to add, remove or replace, remote only / include / prefer / exclude, a salary action, industries and title words to skip, skills to require) and `ask_question`. The model only says what to change; code applies it to the current settings, so the numbers never depend on the model: "higher pay" raises the minimum by 20%, or sets it to the middle of the pay the jobs on screen list, or asks for a figure when few of them list any; an amount like "18 LPA" is read from the message; remote changes only if the message mentions it. The changed fields then go through the same routing as before, and the reply says what changed ("Updated: remote roles included and ranked first; skipping fintech companies"). If the tool call fails, one structured call does the refinement instead.

**Your ratings shape the ranking.** A thumbs up or down is saved with a snapshot of the job. The next ranking for that user moves a job they passed on to the bottom, a job they liked up a little, and jobs that resemble either (by embedding similarity, calibrated so only related postings count) up or down by a few points, and the card says why ("Like Backend Engineer at Amazon, which you passed on"). "Re-rank with my ratings" on the review page re-ranks the jobs found without searching again.

**Durable runs.** The checkpointer saves the graph's state after every node; what a restart loses is the task driving it. Each run's status is recorded in `search_runs`, and on startup runs still marked running are continued from their last checkpoint (`astream(None)`), at most twice and only if active in the last 6 hours. The page reconnects with backoff when the stream drops or the server says it's restarting, so a deploy in the middle of a search costs the node that was running, not the search. Tested by killing the server mid-analysis: on restart the run picked up at the analysis step, with the plan and search already done.

**Comparing iterations.** `GET /api/jobs/sessions/{id}/changes` reads the review points out of the checkpoint history (the checkpoints where the graph is about to run `hitl`, one per iteration) and compares two of them: what the user asked, which settings changed, and which jobs are new, dropped out or moved. The review page shows it as "What changed" and marks cards New or ↑3.

**Per-node reliability.** Each working node has a retry policy and a timeout (search: 3 tries, 90s; analysis: 2 tries, 300s for the Gemini fallback; planning and ranking: 2 tries, 120s). Only failures worth repeating are retried: a timeout, a dropped connection, a 5xx or a database disconnect; a bug fails at once. Nodes return only the fields they change, and list fields have reducers: the search log and analyzed jobs are appended to, seen listings merged, and a new plan replaces them with an explicit marker. CPU work (embedding) runs in a thread so the timeout can stop it.

**Planner agent.** A Groq tool-calling loop with two tools: `probe_search(title, location)` fetches page 1 of live listings so the agent can see what a title really brings back, and `submit_plan(...)` commits to search terms, extra locations, remote, title words to exclude and result depth. Probes go through the same cached MCP client as the search, so they cost no extra API calls. Code then enforces the rules a plan must follow: the requested role and the user's locations are always searched, remote only when allowed, and an exclusion needs evidence (a word the agent saw in a probed title). If tool calling fails, the plan comes from one structured call (Groq, then Gemini), then from fixed rules; the trace records which.

**Grounded explanations.** Written when a job card is opened, not during the search, so a search makes no explanation calls for jobs nobody reads. The model gets the job's requirements and the resume's own lines and writes `strength {requirement, resume_quote}`, `gap {requirement, how_to_close}` and `verdict` items, one JSON object at a time, so each can be streamed (Groq's strict structured outputs can't be). Every item is checked against the schema and then by code before it's sent: the quote must be in the resume (punctuation and spacing aside, and then the resume's own words are shown), the requirement must be one the job lists, a named skill must appear in the quote that backs it, a gap can't contradict skills the ranker found, and the verdict can't name skills from neither side. Anything that fails is dropped and counted ("2 claims that couldn't be backed up were left out"). Results are cached for a week by job, exact resume version and prompt version; a second viewer joins a run in progress, and a run finishes and is cached even if the card is closed.

**Reflection.** After ranking, if fewer than 4 jobs are a good or strong match, the graph loops back: the planner sees the previous plan and what it found (strong matches, off-target titles, top results) and broadens with new titles, deeper pages, places a commute away or remote. Only listings not seen before are analyzed, and after 2 rounds it stops and shows the best available.

**Company job index.** Many companies host their careers page on Greenhouse, Lever or Ashby, each of which has a public API meant for showing those jobs elsewhere. A background job refreshes a verified list of 75 company boards (`app/data/company_boards.json`) once a day into PostgreSQL, keeping only jobs open to someone in India: an Indian city, or remote without being tied to another country ("Remote, Global" yes, "Remote, United Kingdom" no). Searches query the table instead of an API, so they cost nothing, take milliseconds and come with full descriptions and direct apply links; a cross-posted job keeps the company's own posting. A board that fails to fetch keeps its previous jobs, and each board's last sync is recorded. To refresh by hand: `python -m app.ingestion.company_boards`.

**Job description analysis.** The model reads an excerpt built from each posting's requirements, nice-to-haves and responsibilities (company background, benefits and legal text are left out), with the job title, and returns required and preferred skills, seniority, experience, employment type and duties. Code then checks the answer against the whole posting: years of experience, seniority from the title and employment type are read by rules and win where the posting states them, so a number the model guessed is dropped; every skill must appear in the posting, names are normalized ("ReactJS" to "React"), soft skills are dropped, and alternatives stay one requirement ("Django or Flask" is matched by either). A job the model skips is asked about again, and one it can't analyze gets a rules-only analysis rather than vanishing from the results.

**Search log.** Each plan, search and decision is recorded with its numbers, streamed as progress ("Only 2 strong matches so far. Broadening the search...") and shown on the results page as a timeline.

## Core capabilities

### Candidate profile

- Email/password registration and JWT-based login
- PDF and Word (.docx) upload, file type checked from the file's bytes; two-column PDF layouts are read column by column
- Hidden-text defense: white-on-white or microscopic text (a known trick for gaming AI screeners) is left out and reported, and hidden instructions are rejected
- Scanned, image-only PDFs are read with Gemini's vision model
- Prompt-injection checks that survive look-alike letters, zero-width characters and spaced-out words
- Email and phone are masked before resume text is sent to an LLM, then restored from local extraction
- Structured extraction of basics, skills, experience, education, and projects (JSON-schema constrained LLM output)
- Skill taxonomy: aliases normalized ("JS" → JavaScript, "Postgres" → PostgreSQL), and skills found in projects and experience bullets added with their source
- Evidence-backed verification: every extracted value is matched against the resume text and marked verified, partial or not found, with the quote it was found in; skills that can't be found are not used for matching
- Profile check on the dashboard shows what couldn't be verified
- Re-uploading the same resume reuses the stored result instead of calling the LLM again
- Years of experience computed from the dated roles on the resume, with overlapping roles counted once

### Personalized job discovery

- Conversational search: a request in the user's own words becomes structured settings (role, locations, remote, salary, level, skills to require, roles to avoid); missing information is asked for, and anything taken from the resume is said
- Salary amounts like "12 LPA", "1.2 crore" or "80k a month" are parsed in code, and the summary shown back is built from the final settings, so it always matches what is searched
- Planner agent with tool calls and a reflect-and-broaden loop (see the workflow above)
- Off-target titles are dropped before analysis ("Technical Support Engineer" for "Software Engineer", "Backend Support Engineer" for "Backend Engineer"), and so are titles with excluded words
- Adzuna calls per round are budgeted and repeated calls served from a short-lived cache, to stay within the free quota
- Concurrent searches across Adzuna, RemoteOK and the company job index (about 1,500 jobs from 75 companies' own careers boards) through an MCP server
- City spellings are matched (Bangalore/Bengaluru, Gurgaon/Gurugram), and remote jobs limited to another country are dropped
- Long postings are analyzed from their requirements, not their "About us", within Groq's per-minute token limit
- Cross-source deduplication using normalized title and company keys; sources are interleaved so remote listings aren't crowded out
- Salaries carry their currency (INR/GBP/USD/... per source); the salary filter only compares like with like
- Searches run in the background with live progress over server-sent events; closing the tab doesn't stop them, and reconnecting replays the result

### Live demo for visitors

- "Try the live demo" on the landing page or sign-in page creates a private guest account with a sample profile, so a recruiter can run the whole agent without signing up
- The sample profile is built once from a synthetic resume by the real parser (`python -m app.demo.build_profile`) and copied for each guest, so starting a demo calls no model
- What a guest can spend is counted with one conditional `UPDATE` (no double spending under concurrent requests): searches and refinements, explanations not yet cached, and uploads per guest, plus daily caps across all guests, all set by environment variables (`GUEST_SEARCH_LIMIT`, `GUEST_DAILY_SEARCHES`, ...)
- Guests, their profile, ratings, run records and search checkpoints are deleted after 24 hours by an hourly job; their login expires at the same time

### Search history and saved jobs

- "My searches" lists earlier searches with what they found; opening one shows its results and ratings as they were left, and it can be refined further. A search still running keeps going when the page is closed and can be picked up from the list
- Jobs can be saved from any results and marked as applied. A saved job is a copy taken on the server, so it outlives the search and the posting

### Explainable review

- Job-description analysis checked against the posting, measured on a labelled evaluation set (see Testing)
- Ranking on detail: each past role and project is embedded on its own, and every requirement is matched to the one that shows it best, alongside skill coverage (by name, alias or mention in the resume), title, experience, seniority, employment type, location and remote preference, and how recent the posting is
- Weights learned from graded candidate-job pairs and refitted from users' thumbs up/down (see Testing)
- Matches shown as Strong / Good / Stretch / Weak rather than a percentage the model isn't precise enough to give
- Grounded explanations: open a job card and a verdict, the strengths (each with a quote from the resume and where it's from) and the gaps (each with a step to close it) stream in
- Human-in-the-loop checkpoint before approval
- Refinement in plain language through a typed tool call: changes to what or where to search re-plan; pay, remote-first and ratings re-rank existing listings
- Thumbs up/down that move similar jobs in later rankings, and "What changed" between review rounds
- "How I searched" timeline: probes, plans, searches and reflection decisions
- Session persistence through LangGraph PostgreSQL checkpoints; searches a restart cuts off continue on startup

## Technology stack

| Area | Technologies |
| --- | --- |
| Frontend | React 19, TypeScript, Vite, React Router, TanStack Query, Playwright |
| Backend | Python 3.11, FastAPI, Uvicorn, Pydantic, SQLAlchemy, Alembic |
| AI orchestration | LangGraph, LangChain, Groq, Google Gemini |
| Integrations | MCP, Adzuna, RemoteOK, Greenhouse/Lever/Ashby job-board APIs |
| Data and performance | PostgreSQL, asyncpg, LangGraph Postgres checkpointer, Upstash Redis |
| Security and reliability | JWT, Argon2 password hashing, rate limiting, input guardrails |
| Delivery | GitHub Actions, SSH deployment to AWS EC2, Nginx, systemd |

## Repository structure

```text
careerpilot_ai/
├── backend/
│   ├── app/
│   │   ├── agents/          # LangGraph nodes, routing, state, and HITL flow
│   │   ├── api/             # Authentication routes
│   │   ├── core/            # Parsing, matching, caching, security, guardrails
│   │   ├── data/            # Company careers boards to index
│   │   ├── ingestion/       # Daily company job-board ingestion
│   │   ├── mcp_servers/     # Job-board MCP server and client
│   │   └── models/          # SQLAlchemy and Pydantic models
│   ├── alembic/             # Database migrations
│   ├── tests/               # Backend integration tests
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/             # Typed API clients
│   │   ├── components/      # Job cards, score ring, inputs, route protection
│   │   ├── context/         # Auth and search session state
│   │   └── pages/            # Auth, dashboard, search, review, upload views
│   ├── tests/               # Playwright E2E tests
│   └── package.json
└── .github/workflows/
    ├── e2e.yml              # CI: backend, services, migrations, E2E tests
    └── cd.yml               # CD: deploys after successful CI on main
```

## Getting started

### Prerequisites

- Python 3.11+
- Node.js 24+
- PostgreSQL 15+
- Redis-compatible cache (optional for local development)
- API credentials for Groq, Gemini, Adzuna, and RemoteOK as applicable

### 1. Clone and configure

```bash
git clone <repository-url>
cd careerpilot_ai
```

Create `backend/.env` with values for your environment:

```dotenv
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/careerpilot
# Signs login tokens; the app won't start with this example value. Make one with:
#   python -c "import secrets; print(secrets.token_hex(32))"
JWT_SECRET_KEY=replace-with-a-long-random-secret
GROQ_API_KEY=your-groq-key
GEMINI_API_KEY=your-gemini-key
ADZUNA_APP_ID=your-adzuna-app-id
ADZUNA_APP_KEY=your-adzuna-app-key
ADZUNA_COUNTRY=in
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173

# Optional: searches allowed to run at once (others wait in line); default 2
MAX_CONCURRENT_SEARCH_RUNS=2

# Optional: postings older than this many days are left out, as most are already filled; default 60
MAX_POSTING_AGE_DAYS=60

# Optional: Adzuna calls per minute your plan allows; default 25 (the free plan)
ADZUNA_CALLS_PER_MINUTE=25

# Optional: company job index refresh (hours between syncs, default 24; "off" disables it)
COMPANY_BOARD_SYNC_HOURS=24
COMPANY_BOARD_SYNC=on

# Optional: ranking models (defaults come from backend/app/data/ranking_weights.json).
# Changing EMBEDDING_MODEL needs a refit; RERANKER_MODEL=off, or a cross-encoder name to force the second pass
EMBEDDING_MODEL=
RERANKER_MODEL=

# Optional Redis cache
UPSTASH_REDIS_REST_URL=
UPSTASH_REDIS_REST_TOKEN=
```

Never commit real credentials. `backend/.env` is ignored by Git.

### 2. Start the backend

PowerShell:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --reload --port 8000
```

On Windows, keep `--reload`: without it Uvicorn uses an event loop that psycopg's async mode can't run on.

The API health endpoint is available at `http://localhost:8000/health`.

The company job index fills itself a minute after startup, then daily. To fill it straight away:

```powershell
python -m app.ingestion.company_boards
```

### 3. Start the frontend

In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Testing and quality checks

Backend tests (all external calls are mocked, so no API keys or database are needed):

```powershell
cd backend
pip install -r requirements-dev.txt
pytest
```

Job-description analysis evaluation (calls the real model, so it needs the API keys):

```powershell
cd backend
python -m evals.run_jd_eval
```

It scores the analyzer on 8 hand-labelled postings written to cover the hard cases (requirements after a long "About us", experience stated at the end, nice-to-haves, alternatives, soft-skill filler, an internship, a contract, a short snippet). Against the previous analyzer, with the same model:

| Metric | Before | After |
| --- | --- | --- |
| Required skills found | 97% | 100% |
| Skill precision | 85% | 94% |
| Experience | 88% | 100% |
| Seniority | 50% | 88% |
| Employment type | 62% | 100% |

Ranking evaluation and weight fitting (runs the models locally, no API keys):

```powershell
cd backend
python -m app.ranking.fit_weights                 # compare models, fit, write app/data/ranking_weights.json
python -m app.ranking.fit_weights --feedback      # also learn from users' thumbs up/down (needs the database)
python -m app.ranking.fit_weights --no-write      # report only
```

The data is in `backend/evals/ranking`: 55 real postings (analysis only), 6 synthetic candidates (backend, data analyst, ML, DevOps, product, frontend) and a 0-3 grade for each of the 330 pairs. Every signal is a number from 0 to 1 and the score is a weighted average of them. The weights are fitted on pairs of jobs the same candidate graded differently (the better one should score higher), kept non-negative and pulled toward hand-set starting weights, since the data is small. Results are for candidates left out of the fit (leave one candidate out):

| Ranker | NDCG@10 | Pairs in the right order |
| --- | --- | --- |
| Previous matcher (one MiniLM embedding of the whole resume, fixed weights) | 0.680 | 89.8% |
| New signals, MiniLM, starting weights | 0.883 | 97.9% |
| New signals, e5-small, fitted | 0.876 | 97.8% |
| New signals, bge-small, fitted (used) | **0.914** | **98.5%** |
| ... plus cross-encoder re-ranking of the top 20 | 0.893 | 98.3% |

The cross-encoder (ms-marco-MiniLM-L-6-v2) didn't help: it was trained to match search queries to passages, not resumes to jobs. Its pass is fitted and kept, but off by default, which also saves about 90 MB on a small server. The grades are hand-assigned and the set is small, so these numbers compare rankers rather than promise accuracy; thumbs feedback from real searches is how the weights should keep improving. Tier cut-offs are fitted on the held-out scores. With the final weights, none of the 299 pairs graded "not a fit" comes out Good or Strong, and 7 of the 11 jobs rated Good or Strong were graded good or strong (the other 4 a stretch).

Ranking check (runs on GitHub before every deploy, and stops it if ranking got worse; no API keys):

```powershell
cd backend
python -m evals.run_ranking_eval             # compare with evals/ranking/ranking_baseline.json
python -m evals.run_ranking_eval --update    # accept the current scores as the new standard
```

AI call report (needs the database). Every AI call is recorded with its step, model, time, tokens and result, and kept for 30 days. No prompts, replies, resume text or user ids are stored:

```powershell
cd backend
python -m app.ai_report --days 7
```

`tests/test_ai_misbehaving.py` covers what happens when the AI answers badly: broken or empty replies, invented skills, and job posts carrying instructions for the AI.

Frontend lint and production build:

```powershell
cd frontend
npm run lint
npm run build
```

Frontend E2E tests require the backend and test services configured. The CI workflow provisions PostgreSQL and Redis, runs migrations, starts the API, performs a health check, installs Playwright browsers, and runs the browser suite:

```powershell
cd frontend
npx playwright install
npx playwright test
```

## CI/CD

The delivery pipeline is intentionally gated:

```mermaid
flowchart LR
    Push[Push or pull request] --> CI[GitHub Actions: E2E Tests]
    CI -->|Success on main| CD[GitHub Actions: CD]
    CI -->|Failure| Stop[No deployment]
    CD --> SSH[SSH to AWS EC2]
    CD --> Build[Build frontend on the runner]
    SSH --> Deploy[Pull code, install packages, migrate DB]
    Deploy --> Restart[Restart backend]
    Restart --> Health[Backend health check]
    Build --> Publish[Publish frontend]
    Health --> Publish
```

- **CI:** PostgreSQL and Redis services, backend setup, Alembic migrations, API health check, and Playwright tests.
- **CD:** Triggered only after the `E2E Tests` workflow completes successfully for `main`; manual dispatch remains available.
- **Deployment target:** AWS EC2 with systemd-managed backend and Nginx-served frontend.
- **Short interruptions:** The site keeps running while packages install and the frontend builds; only the backend restart interrupts it. A failure before that leaves the running version in place.
- **Deployment verification:** The workflow waits for `/health` before reporting success.

Required GitHub repository secrets for deployment:

- `EC2_HOST`
- `EC2_USER`
- `EC2_SSH_KEY`

## API surface

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/auth/register` | Create an account and receive a token |
| `POST` | `/api/auth/login` | Authenticate with OAuth2 form credentials |
| `POST` | `/api/auth/guest` | Start a private demo account with a sample resume (24 hours) |
| `GET` | `/api/auth/me` | The signed-in user; for a guest, what's left of the demo allowance |
| `POST` | `/api/auth/guest/keep` | Turn the demo into an account, keeping an uploaded resume |
| `POST` | `/api/auth/delete-account` | Delete the account with its resume, searches, saved jobs and ratings (needs the password) |
| `GET` | `/api/profile/status` | Read the current candidate profile summary |
| `POST` | `/api/resume/upload` | Parse and verify a PDF or Word resume |
| `POST` | `/api/jobs/chat` | Start a search from a request in plain language, or get a follow-up question |
| `POST` | `/api/jobs/search` | Start a background job search from structured settings; returns a `session_id` |
| `POST` | `/api/jobs/resume` | Approve, refine (structured or in plain language) or re-rank with your ratings a search paused for review |
| `GET` | `/api/jobs/sessions/{session_id}/changes` | What changed between two review rounds, from the checkpoint history |
| `GET` | `/api/jobs/sessions/{session_id}/events` | Server-sent events: progress, then the result (safe to reconnect) |
| `GET` | `/api/jobs/sessions/{session_id}/jobs/{job_id}/explanation` | Server-sent events: one job's verified strengths, gaps and verdict, then the whole explanation (cached) |
| `POST` | `/api/jobs/feedback` | Thumbs up or down on a ranked job; shapes this user's later rankings |
| `GET` | `/api/searches` | The user's searches, the last used first |
| `GET` | `/api/searches/{session_id}/ratings` | The thumbs up and down given in a search |
| `DELETE` | `/api/searches/{session_id}` | Delete a search and its results |
| `GET`, `POST` | `/api/saved-jobs` | List saved jobs, or save one from a search's results |
| `PATCH`, `DELETE` | `/api/saved-jobs/{id}` | Mark a saved job as applied (or undo it), or remove it |
| `GET`, `HEAD` | `/health` | 200 when the app and its database work, 503 otherwise |

## Engineering highlights

- Non-blocking I/O end to end: async Groq/Gemini, Upstash and HTTP clients; PDF parsing and embeddings run in worker threads
- Background search runner with a concurrency cap, SSE keep-alives and graceful shutdown
- MCP job-board server called in-process (no subprocess per call); RemoteOK's feed is downloaded once and shared across search terms
- Daily ingestion pipeline from three hiring-system APIs into a PostgreSQL index, with whole-word title search, per-board replacement and failure isolation
- Pooled PostgreSQL connections for LangGraph checkpoints
- Structured outputs on Groq with schema validation; a schema mismatch or exhausted rate limit falls back to Gemini with the same schema
- Search plans cached per request and skill set (degraded plans aren't cached), so repeated searches skip the planner and different candidates never share plans
- Logging out (or an expired login) clears cached API data and the tab's search results
- Typed React API clients and query-based server state
- LangGraph checkpointing for resumable search sessions, with interrupted runs continued on startup
- Per-node retry policies and timeouts, and partial state updates merged by reducers
- MCP tool boundary for external job-board integrations
- Concurrent fan-out with graceful per-source failure handling
- Deterministic job deduplication to improve cache reuse
- Rate limits on authentication, resume upload, and job-search endpoints
- Daily limits per account and for the whole site, counted by one conditional upsert so concurrent requests can't pass them. Per account: 20 searches and refinements, 50 new explanations, 10 uploads, 60 chat messages. Set with `DAILY_SEARCHES_PER_USER`, `DAILY_SEARCHES_SITE` and so on (`app/core/usage.py`)
- `/health` queries the database (503 when it can't be reached), and connections the database dropped are replaced before they're used
- Database migrations tracked with Alembic
- Automated browser coverage and deployment health verification

## Project status

CareerPilot AI is an active portfolio project demonstrating end-to-end AI application engineering: product workflow design, agent orchestration, external integrations, persistence, security controls, testing, and deployment automation.
