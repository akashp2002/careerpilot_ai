# Development

How to run, test and deploy CareerPilot AI. For how it works, see [Architecture](ARCHITECTURE.md).

## Getting started

### Prerequisites

- Python 3.11+
- Node.js 24+
- PostgreSQL 15+
- Redis-compatible cache (optional for local development)
- API keys for Groq, Gemini and Adzuna (RemoteOK and the company boards need none)

### 1. Clone and configure

```bash
git clone https://github.com/akashp2002/careerpilot_ai.git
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

Resume evidence evaluation (the rules part also runs as a unit test):

```powershell
cd backend
python -m evals.run_evidence_eval         # the rules alone, no API keys
python -m evals.run_evidence_eval --ai    # with the model for the pairs the rules leave open
```

It grades 60 requirement and resume line pairs, written and labelled by hand for this check, not taken from real resumes. Half were used to write the rules and the prompt; these are the results on the other 30:

| Metric | Quote check only (before) | Rules and model |
| --- | --- | --- |
| Weak evidence shown as proof | 11 of 11 | 0 of 11 |
| Real proof called weak | 0 of 19 | 1 of 19 |
| Same grade as the label | - | 28 of 30 |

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
| New signals, bge-small, fitted | 0.914 | 98.5% |
| ... plus cross-encoder re-ranking of the top 20 | 0.893 | 98.3% |
| The same fitted weights, plus the main-language rule (used) | **0.940** | **98.9%** |

**The main-language rule** (`app/core/stacks.py`). Counting matched skills rated a Ruby on Rails job a strong match for a Python developer, because its title, city and "REST APIs" all fitted. Languages and their frameworks are now grouped, and a job built on a language the candidate doesn't know loses points and can't be shown as Good or Strong; a title such as "Python Developer" counts as the role a Python backend engineer searched for. The weights were fitted without the candidate being scored, but the rule itself was designed with all of them in view, so part of the rise from 0.914 may not carry over to new people. Refitting the weights with the rule in place scored about the same (0.942; 0.935 with the cross-encoder), but its tier cut-offs recommended 2 jobs graded "not a fit", so the earlier weights were kept. Run the ranking check before keeping any refit.

`real_search.json` holds the first 20 results of one real search, rebuilt from the result cards and graded by an AI assistant (not yet reviewed by a person). The size of the penalty was chosen on it. Its NDCG@10 went from 0.352 to 0.774.

**Never a good match.** Two other kinds of job are also kept out of Good and Strong: ones far above the candidate's level, and postings that list no skills and no duties (Adzuna cuts descriptions at 500 characters, which can leave only a paragraph about the company). `real_search_2.json` holds all 39 results of the search that showed the need, graded the same way as the first. The cut-off and these rules were chosen on it and the graded pairs, so neither search measures how the ranker does on new people.

A job that states far more years than the candidate has (they have under 70% of them, and are more than a year and a half short) is kept out of Good and Strong too: 4 years against 9+, but not against 5+. The agent evaluation showed the need. In the graded pairs every such job was graded a stretch at best, and the rule changes none of the scores of the ranking check. There are few such jobs, so the exact cut-off is a judgement: shares from 50% to 80% did about as well.

The cross-encoder (ms-marco-MiniLM-L-6-v2) didn't help: it was trained to match search queries to passages, not resumes to jobs. Its pass is fitted and kept, but off by default, which also saves about 90 MB on a small server. The grades are hand-assigned and the set is small, so these numbers compare rankers rather than promise accuracy; thumbs feedback from real searches is how the weights should keep improving. The Strong and Stretch cut-offs are fitted on the held-out scores. The fitted Good cut-off (0.871) was too strict: a real search ended with no good match among 39 jobs, so it was lowered by hand to 0.77. None of the 299 pairs graded "not a fit" comes out Good or Strong, and 12 of the 21 jobs rated Good or Strong were graded good or strong (the other 9 a stretch).

**Choosing what to read** (`app/core/shortlist.py`). The model reads 25 jobs in the first round, and which ones used to depend on their ids rather than the resume. On the graded data, jobs graded good or strong that were among the 25 read:

| Order | 6 candidates, 55 jobs each | Second real search, 39 jobs |
| --- | --- | --- |
| By job id (before) | 6 of 14 | 4 of 7 |
| Quick score (used) | 14 of 14 | 7 of 7 |

The quick score uses the ranker whose weights were fitted on these grades, and the first set mixes six kinds of role, which makes it easier than a real search. Most Adzuna texts weren't kept, so they were rebuilt from the analysis. Read it as a large improvement over the old order, not as proof that no good job is missed. The check below watches a harder version (15 places) as `good_jobs_read`.

Ranking check (runs on GitHub before every deploy, and stops it if ranking got worse; no API keys):

```powershell
cd backend
python -m evals.run_ranking_eval             # compare with evals/ranking/ranking_baseline.json
python -m evals.run_ranking_eval --update    # accept the current scores as the new standard
```

Agent evaluation (runs on GitHub before every deploy, and stops it if the agent got worse; no API keys):

```powershell
cd backend
python -m evals.run_agent_eval                   # recorded AI replies, compared with evals/agent/baseline.json
python -m evals.run_agent_eval --only refinement # one group or scenario
python -m evals.run_agent_eval --ai              # ask the real AI for replies not recorded for the current prompts
python -m evals.run_agent_eval --update          # accept the current scores as the new standard
```

The ranking check grades one step. This one runs the whole agent, from the user's words to the ranked list, through 48 scenarios: first searches, unclear or impossible requests, changes to a search, jobs passed on, and job boards or the AI failing. Only the outside is replaced (`evals/agent/world.py`): the job boards answer from 168 made-up postings, through the same HTTP calls and database rows the app reads, and the AI's replies are recordings. What each request means is written by hand (`scenarios.json`) and which jobs are right follows from the facts of the postings (`postings.txt`), so no AI grades anything. A scenario succeeds when the request was understood, no shown job breaks something the user insisted on, and at least 3 right jobs are in the first 10 (or all of them, if there are fewer).

The first run found four mistakes in the code. "No fintech" in a first message was looked for in job titles only; avoided later, it left the fintech jobs already found, because their text was no longer kept; "only remote" left the jobs in cities; and a city the user took out could come back when the search was widened. It also showed jobs asking for 9 or more years as good matches for someone with 4. Before and after fixing these:

| Metric | Before | After |
| --- | --- | --- |
| Scenarios that succeeded | 42 of 48 | 47 of 48 |
| Shown jobs that break nothing the user insisted on | 95.7% | 100% |
| Good and Strong matches that are defensible | 93.2% | 96.9% |
| Right jobs that were read | 88.1% | 88.7% |
| Right jobs in the first 10 | 85.9% | 88.9% |
| Scenarios with a failing job board or AI that still succeeded | 5 of 5 | 5 of 5 |

The mistakes were found and fixed on these same scenarios, so the rise shows that they are gone, not how the agent does on requests it wasn't tested with. Still open: one search for backend jobs never tried the title "Python Developer", and a few jobs of a neighbouring kind (a QA role, a data entry role) are still called good matches.

What the numbers don't say. The postings are made up and cleaner than real ones, and the scenarios were written by the people who built the agent, so this finds mistakes and compares versions; it doesn't promise a success rate for real users. With recorded replies it tests the code around the AI: after changing a prompt or a model, run it with `--ai`, which asks again only what the change affects (a replay says so when a reply belongs to an older prompt). The recordings come from the app's own models, mostly run by Cloudflare Workers AI and partly by Groq, so the answers can differ a little from production, and the AI times are not Groq's. `--ai` uses `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` from `.env`, which nothing else reads; recording everything took about 7,100 of the 10,000 free units a day. `--host groq` asks Groq instead and takes from the quota the live app uses. The share of wasted job-board calls is high partly because the made-up market is small.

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

- **CI:** Backend tests, the ranking check, Alembic migrations, an API health check and Playwright tests in three browsers, with PostgreSQL and Redis services.
- **CD:** Triggered only after the `E2E Tests` workflow completes successfully for `main`; manual dispatch remains available.
- **Deployment target:** AWS EC2 with systemd-managed backend and Nginx-served frontend.
- **Short interruptions:** The site keeps running while packages install and the frontend builds; only the backend restart interrupts it. A failure before that leaves the running version in place.
- **Deployment verification:** The workflow waits for `/health` before reporting success.

Required GitHub repository secrets for deployment:

- `EC2_HOST`
- `EC2_USER`
- `EC2_SSH_KEY`

## Repository structure

```text
careerpilot_ai/
├── backend/
│   ├── app/
│   │   ├── agents/          # LangGraph nodes, routing, state, and HITL flow
│   │   ├── api/             # Sign-in, search history and saved jobs routes
│   │   ├── core/            # Parsing, matching, caching, security, guardrails
│   │   ├── data/            # Company careers boards to index
│   │   ├── ingestion/       # Daily company job-board ingestion
│   │   ├── mcp_servers/     # Job-board MCP server and client
│   │   └── models/          # SQLAlchemy and Pydantic models
│   ├── alembic/             # Database migrations
│   ├── evals/               # Graded data and quality checks for the AI and the ranking
│   ├── tests/               # Backend tests
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── api/             # Typed API clients
│   │   ├── components/      # Job cards, search chat, inputs, route protection
│   │   ├── context/         # Auth and search session state
│   │   └── pages/           # Landing, auth, dashboard, review, saved jobs and more
│   ├── tests/               # Playwright E2E tests
│   └── package.json
├── docs/                    # Architecture and development guides
└── .github/workflows/
    ├── e2e.yml              # CI: backend tests, ranking check, migrations, E2E tests
    └── cd.yml               # CD: deploys after successful CI on main
```
