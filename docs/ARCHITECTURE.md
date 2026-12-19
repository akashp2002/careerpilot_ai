# Architecture

How CareerPilot AI works in detail. For a quick overview, see the [README](../README.md). To run or test it, see [Development](DEVELOPMENT.md).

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

**Your ratings shape the ranking.** A thumbs up or down is saved with a snapshot of the job. The next ranking for that user moves a job they passed on to the bottom, a job they liked up a little, and jobs that resemble a liked one (by embedding similarity, calibrated so only related postings count) up by a few points. The card says why ("Like Backend Engineer at Amazon, which you liked"). "Re-rank with my ratings" on the review page re-ranks the jobs found without searching again.

**A thumbs down asks why.** On its own it can't say what was wrong: passing on a Python job in Hyderabad used to push down the same kind of job in Bangalore. So the card offers optional reasons, and the reason decides what the vote says about other jobs:

| Reason | Effect on similar jobs | What the card offers to skip |
| --- | --- | --- |
| Not a good match | Move down | - |
| Wrong technology | Only jobs that need that technology move down | Rank jobs that need it lower |
| Pay, location, experience, company, industry | None | Jobs below a pay, in a city, above a number of years, at a company, in an industry |
| Already applied | None; the job goes to the applied ones | - |
| No reason given | Move down half as much | - |

Only "not a good match" and "wrong technology" are used when the ranking weights are refitted.

**What I remember.** The card's offer can be accepted for this search or for every search; the second saves it in `user_preferences`. Nothing is remembered without a yes: a pattern in the ratings (two jobs at one company passed on without a reason) is only a suggestion on the "What I remember" page, where everything saved can be changed, turned off or deleted, and shows the job it came from. A new search starts with the saved preferences, except where the request asks for the opposite: "jobs in Hyderabad" finds them even if Hyderabad is normally skipped. The results page lists what the search left out and lets each one be dropped for that search. Skipped places, companies and industries are removed before any job is read, and a posting that doesn't give its location or years is kept. The rules are in `app/core/avoid.py` and call no model.

**Durable runs.** The checkpointer saves the graph's state after every node; what a restart loses is the task driving it. Each run's status is recorded in `search_runs`, and on startup runs still marked running are continued from their last checkpoint (`astream(None)`), at most twice and only if active in the last 6 hours. The page reconnects with backoff when the stream drops or the server says it's restarting, so a deploy in the middle of a search costs the node that was running, not the search. Tested by killing the server mid-analysis: on restart the run picked up at the analysis step, with the plan and search already done.

**Comparing iterations.** `GET /api/jobs/sessions/{id}/changes` reads the review points out of the checkpoint history (the checkpoints where the graph is about to run `hitl`, one per iteration) and compares two of them: what the user asked, which settings changed, and which jobs are new, dropped out or moved. The review page shows it as "What changed" and marks cards New or ↑3.

**Per-node reliability.** Each working node has a retry policy and a timeout (search: 3 tries, 90s; analysis: 2 tries, 300s for the Gemini fallback; planning and ranking: 2 tries, 120s). Only failures worth repeating are retried: a timeout, a dropped connection, a 5xx or a database disconnect; a bug fails at once. Nodes return only the fields they change, and list fields have reducers: the search log and analyzed jobs are appended to, seen listings merged, and a new plan replaces them with an explicit marker. CPU work (embedding) runs in a thread so the timeout can stop it.

**Planner agent.** A Groq tool-calling loop with two tools: `probe_search(title, location)` fetches page 1 of live listings so the agent can see what a title really brings back, and `submit_plan(...)` commits to search terms, extra locations, remote, title words to exclude and result depth. Probes go through the same cached MCP client as the search, so they cost no extra API calls. Code then enforces the rules a plan must follow: the requested role and the user's locations are always searched, remote only when allowed, and an exclusion needs evidence (a word the agent saw in a probed title). If tool calling fails, the plan comes from one structured call (Groq, then Gemini), then from fixed rules; the trace records which.

**Grounded explanations.** Written when a job card is opened, not during the search, so a search makes no explanation calls for jobs nobody reads. The model gets the job's requirements and the resume's own lines and writes `strength {requirement, resume_quote}`, `gap {requirement, how_to_close}` and `verdict` items, one JSON object at a time, so each can be streamed (Groq's strict structured outputs can't be). Every item is checked against the schema and then by code before it's sent: the quote must be in the resume (punctuation and spacing aside, and then the resume's own words are shown), the requirement must be one the job lists, a named skill must appear in the quote that backs it, a gap can't contradict good evidence in the resume, and the verdict can't name skills from neither side. Anything that fails is dropped and counted ("2 claims that couldn't be backed up were left out"). Results are cached for a week by job, exact resume version and prompt version (but not if the evidence check below couldn't run); a second viewer joins a run in progress, and a run finishes and is cached even if the card is closed. Someone is watching the card load, so when Groq can't answer, both calls go straight to Gemini Flash-Lite, which takes about a second, and writing has a 30 second limit, after which the card offers to try again.

**How much a quote proves** (`app/core/evidence.py`). A real quote can still prove little: "Completed an introductory Kubernetes workshop" names Kubernetes. So the whole resume line behind each quote is graded: *strong* (done at work, in production or with a result), *moderate* (done at work with no result given, or in a project), *weak* (only learned, helped or watched). Word rules settle the clear lines at no cost. Duties ("own the event platform") and lines the rules can't place ("Built the course platform" isn't taking a course) go to the model together, in one call per card at most. It only answers whether the line shows the requirement; the grade stays with the rules. If that call fails or takes over 10 seconds, nothing unproven is shown as a strength. The card lists strong and moderate evidence under "What backs it up", and weak evidence, or a skill that's only in the skills list, under "Mentioned, but weak". A weak quote is replaced when the resume has a better line for the same skill, and a verdict that praises a weak skill is replaced by a plain count. Match scores don't use these grades.

**Reflection.** After ranking, if fewer than 4 jobs are a good or strong match, the graph loops back to the planner with the main reason the other jobs missed. Code counts the reasons from what the analysis, the ranker and the search already recorded, so finding one costs no AI call: too senior (titles of that level are skipped), another language (a title naming theirs is added), a job board that didn't answer (the same searches run again), or too few jobs. What a fix needs is applied by code; the planner also sees the previous plan and what it found, and broadens with new titles, deeper pages, places a commute away or remote. Each reason is acted on once, and a year count the posting doesn't state never counts as a mismatch. Only listings not read before are analyzed, and it stops after 2 rounds, or sooner when a wider round added no good match. The results then suggest what only the user can change, such as allowing remote jobs.

**Company job index.** Many companies host their careers page on Greenhouse, Lever or Ashby, each of which has a public API meant for showing those jobs elsewhere. A background job refreshes a verified list of 75 company boards (`app/data/company_boards.json`) once a day into PostgreSQL, keeping only jobs open to someone in India: an Indian city, or remote without being tied to another country ("Remote, Global" yes, "Remote, United Kingdom" no). Searches query the table instead of an API, so they cost nothing, take milliseconds and come with full descriptions and direct apply links; a cross-posted job keeps the company's own posting. A board that fails to fetch keeps its previous jobs, and each board's last sync is recorded. To refresh by hand: `python -m app.ingestion.company_boards`.

**Choosing what to read.** A search often finds more jobs than the model may read: 25 in the first round and 15 in each broadened one. Every listing first gets a quick score without any AI call: rules read the posting (skills, years, level) and the ranker scores that against the resume. The best are read, with 3 places kept for each source so Adzuna's short descriptions aren't crowded out. The rest wait in the graph's state and compete with the new listings if the search broadens. Waiting jobs whose analysis is already cached are added on top (at most 15), as they cost nothing.

**Must-have skills.** "Must use Python, AWS and FastAPI" is checked against every posting by code, with three answers: the posting names the skill, or something that can't be used without it (FastAPI means Python, Amazon S3 means AWS); the whole posting was read and it isn't there; or it can't be told, because Adzuna gives only the first 500 characters. Jobs with everything are listed first, then the ones that can't be told; those missing something go in a closed section at the end and don't count as good matches when the search decides whether to look wider. The match score is left alone, since it says how well a job fits the resume. The same check decides which jobs the model reads. A preferred skill ("ideally AWS") only adds a little to the score, and a minimum salary removes jobs that state less while marking the many that state nothing.

**Job description analysis.** The model reads an excerpt built from each posting's requirements, nice-to-haves and responsibilities (company background, benefits and legal text are left out), with the job title, and returns required and preferred skills, seniority, experience, employment type and duties. Code then checks the answer against the whole posting: years of experience, seniority from the title and employment type are read by rules and win where the posting states them, so a number the model guessed is dropped; every skill must appear in the posting, names are normalized ("ReactJS" to "React"), soft skills are dropped, and alternatives stay one requirement ("Django or Flask" is matched by either). A job the model skips is asked about again, and one it can't analyze gets a rules-only analysis rather than vanishing from the results.

**Search log.** Each plan, search and decision is recorded with its numbers, streamed as progress ("Only 2 strong matches so far. Broadening the search...") and shown on the results page as a timeline.

## Core capabilities

### Candidate profile

- Email/password registration and JWT-based login
- PDF and Word (.docx) upload, file type checked from the file's bytes; two-column PDF layouts are read column by column
- Hidden-text defense: white-on-white or microscopic text (a known trick for gaming AI screeners) is left out and reported, and hidden instructions are rejected
- Scanned, image-only PDFs are read with Gemini Flash-Lite's vision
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
- Cross-source deduplication on title, company and city (any spelling of it), so the same role in Chennai and in Bangalore stays two jobs; sources are interleaved so remote listings aren't crowded out
- Salaries carry their currency (INR/GBP/USD/... per source); the salary filter only compares like with like
- Searches run in the background with live progress over server-sent events; closing the tab doesn't stop them, and reconnecting replays the result

### Live demo for visitors

- "Try the live demo" on the landing page or sign-in page creates a private guest account with a sample profile, so a recruiter can run the whole agent without signing up
- The sample profile is built once from a synthetic resume by the real parser (`python -m app.demo.build_profile`) and copied for each guest, so starting a demo calls no model
- What a guest can spend is counted with one conditional `UPDATE` (no double spending under concurrent requests): searches and refinements, explanations not yet cached, and uploads per guest, plus daily caps across all guests, all set by environment variables (`GUEST_SEARCH_LIMIT`, `GUEST_DAILY_SEARCHES`, ...)
- Guests, their profile, ratings, saved preferences, run records and search checkpoints are deleted after 24 hours by an hourly job; their login expires at the same time

### Search history and saved jobs

- "My searches" lists earlier searches with what they found; opening one shows its results and ratings as they were left, and it can be refined further. A search still running keeps going when the page is closed and can be picked up from the list
- Jobs can be saved from any results and marked as applied. A saved job is a copy taken on the server, so it outlives the search and the posting

### Explainable review

- Job-description analysis checked against the posting, measured on a labelled evaluation set (see Testing)
- Ranking on detail: each past role and project is embedded on its own, and every requirement is matched to the one that shows it best, alongside skill coverage (by name, alias or mention in the resume), title, experience, seniority, employment type, location and remote preference, and how recent the posting is. A job is never shown as a good or strong match if it's built on a programming language the candidate doesn't know, is far above their level, or lists no skills or duties
- Weights learned from graded candidate-job pairs and refitted from users' thumbs up/down (see Testing)
- Matches shown as Strong / Good / Stretch / Weak rather than a percentage the model isn't precise enough to give
- Grounded explanations: open a job card and a verdict, the strengths (each with a quote from the resume and where it's from) and the gaps (each with a step to close it) stream in
- Human-in-the-loop checkpoint before approval
- Refinement in plain language through a typed tool call: changes to what or where to search re-plan; pay, remote-first and ratings re-rank existing listings
- Thumbs up/down with an optional reason that decides how similar jobs move, preferences saved only on a yes, and "What changed" between review rounds
- "How I searched" timeline: probes, plans, searches and reflection decisions
- Session persistence through LangGraph PostgreSQL checkpoints; searches a restart cuts off continue on startup

## Engineering highlights

- Non-blocking I/O end to end: async Groq/Gemini, Upstash and HTTP clients; PDF parsing and embeddings run in worker threads
- Background search runner with a concurrency cap, SSE keep-alives and graceful shutdown
- MCP job-board server called in-process (no subprocess per call); RemoteOK's feed is downloaded once and shared across search terms
- Daily ingestion pipeline from three hiring-system APIs into a PostgreSQL index, with whole-word title search, per-board replacement and failure isolation
- Pooled PostgreSQL connections for LangGraph checkpoints
- Structured outputs on Groq with schema validation; a schema mismatch or exhausted rate limit falls back to Gemini with the same schema
- Where someone is waiting for the answer (chat, refining, reading a resume, explanations), Groq gets a few seconds and isn't waited for when it's busy; Gemini Flash-Lite is asked instead, and the whole step has a time limit (chat 15 seconds, a resume 35, a scan 20 more), after which the user is asked to try again
- Job analyses cached for 14 days under a hash of the posting's title and text, plus the model, prompt and output format that read it. An edited posting is read again as soon as its new text is fetched, even though its id is the same, and one posting listed under two ids is read once. Location, salary, date and link always come from the listing. Analyses made by rules alone aren't cached (`app/core/job_cache.py`)
- Search plans cached for 6 hours under a hash of exactly what the planner is told (the request, the user's wording, recent titles, years, city, top skills), its prompt, tools and model (degraded plans aren't cached). A repeated search skips the planner, and two people share a plan only if the planner would be asked the same thing for both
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

## API surface

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `POST` | `/api/auth/register` | Create an account and receive a token |
| `POST` | `/api/auth/login` | Authenticate with OAuth2 form credentials |
| `POST` | `/api/auth/guest` | Start a private demo account with a sample resume (24 hours) |
| `GET` | `/api/auth/me` | The signed-in user; for a guest, what's left of the demo allowance |
| `POST` | `/api/auth/guest/keep` | Turn the demo into an account, keeping an uploaded resume |
| `POST` | `/api/auth/delete-account` | Delete the account with its resume, searches, saved jobs, ratings and preferences (needs the password) |
| `GET` | `/api/profile/status` | Read the current candidate profile summary |
| `POST` | `/api/resume/upload` | Parse and verify a PDF or Word resume |
| `POST` | `/api/jobs/chat` | Start a search from a request in plain language, or get a follow-up question |
| `POST` | `/api/jobs/search` | Start a background job search from structured settings; returns a `session_id` |
| `POST` | `/api/jobs/resume` | Approve, refine (structured or in plain language) or re-rank with your ratings a search paused for review |
| `GET` | `/api/jobs/sessions/{session_id}/changes` | What changed between two review rounds, from the checkpoint history |
| `GET` | `/api/jobs/sessions/{session_id}/events` | Server-sent events: progress, then the result (safe to reconnect) |
| `GET` | `/api/jobs/sessions/{session_id}/jobs/{job_id}/explanation` | Server-sent events: one job's verified strengths, gaps and verdict, then the whole explanation (cached) |
| `POST` | `/api/jobs/feedback` | Thumbs up or down on a ranked job, with an optional reason; shapes this user's later rankings and answers with a setting to offer |
| `GET`, `POST` | `/api/preferences` | What is remembered for every search, with suggestions; save one, or say no to a suggestion |
| `PATCH`, `DELETE` | `/api/preferences/{id}` | Change a saved preference, turn it on or off, or delete it |
| `GET` | `/api/searches` | The user's searches, the last used first |
| `GET` | `/api/searches/{session_id}/ratings` | The thumbs up and down given in a search |
| `DELETE` | `/api/searches/{session_id}` | Delete a search and its results |
| `GET`, `POST` | `/api/saved-jobs` | List saved jobs, or save one from a search's results |
| `PATCH`, `DELETE` | `/api/saved-jobs/{id}` | Mark a saved job as applied (or undo it), or remove it |
| `GET`, `HEAD` | `/health` | 200 when the app and its database work, 503 otherwise |
