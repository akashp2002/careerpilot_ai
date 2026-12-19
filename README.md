# CareerPilot AI

[![Tests](https://github.com/akashp2002/careerpilot_ai/actions/workflows/e2e.yml/badge.svg)](https://github.com/akashp2002/careerpilot_ai/actions/workflows/e2e.yml)

**An AI agent that finds jobs matching your resume, and shows the proof for each match.**

Describe the job you want in your own words. The agent plans a search, checks live job boards, reads every posting and ranks the results against your resume. Every strength it claims is backed by a quote from your resume that the code has checked.

### [▶ Try the live demo](https://ai-careerpilot.duckdns.org) · [Watch the video](https://youtu.be/57b9VlmswFI?si=M0Cm4hNoRFQi0x9c).

No sign-up needed: press **Try the live demo** to run a real search with a sample resume. A search usually takes under two minutes.

![A job match explained with quotes from the resume, and a note that three claims that couldn't be backed up were left out](docs/images/explained-match.png)

## What it shows

A complete, deployed product rather than a notebook: the AI agent, backend, frontend, database and AWS deployment.

| Skill | Where to see it |
| --- | --- |
| **AI agents** | A tool-calling planner tests searches before choosing a plan, then searches wider when results are thin ([`planner.py`](backend/app/agents/planner.py)) |
| **Reliable AI output** | Invented skills, quotes and requirements are caught by code and removed ([`explainer.py`](backend/app/core/explainer.py)) |
| **Measuring AI quality** | Ranking is scored on 330 hand-graded matches, and a deploy stops if it gets worse ([`run_ranking_eval.py`](backend/evals/run_ranking_eval.py)) |
| **Testing the whole agent** | 48 scenarios in a made-up job market, from unclear requests to job boards failing, also run before every deploy ([`run_agent_eval.py`](backend/evals/run_agent_eval.py)) |
| **Backend engineering** | Async FastAPI and PostgreSQL, live progress, and searches that continue after a server restart ([`runner.py`](backend/app/agents/runner.py)) |
| **Frontend** | React and TypeScript, tested in Chromium, Firefox and WebKit |
| **DevOps** | Tested code is deployed to AWS EC2 automatically through GitHub Actions |

## Measured results

| What | Before | After |
| --- | --- | --- |
| Agent scenarios that succeeded | 42 of 48 | **47 of 48** |
| Ranking quality (NDCG@10, on candidates left out when fitting the weights) | 0.680 | **0.940** |
| Pairs of jobs put in the right order (same candidates) | 89.8% | **98.9%** |
| Precision of the skills read from job posts | 85% | **94%** |
| Required experience read correctly | 88% | **100%** |

The evaluation sets are small (6 candidates and 55 real jobs for ranking, 8 postings for reading), and the agent scenarios use made-up jobs and recorded AI replies. The agent evaluation found four bugs, which were fixed and checked on the same scenarios. So these numbers compare versions of the system rather than promise accuracy. [How they were measured](docs/DEVELOPMENT.md#testing-and-quality-checks).

## How it works

```mermaid
flowchart LR
    You([Your request<br/>and resume]) --> Plan[Agent plans<br/>and tests searches]
    Plan --> Search[Search live<br/>job boards]
    Search --> Read[AI reads<br/>each posting]
    Read --> Rank[Rank against<br/>your resume]
    Rank --> Check{Enough strong<br/>matches?}
    Check -->|No, up to 2 times| Plan
    Check -->|Yes| Review([You review])
    Review -->|"'add Pune', 'only remote'"| Plan
    Review -->|Approve| Done([Apply])
```

Jobs come from Adzuna, RemoteOK and the careers pages of 75 companies. The agent shows its work: what it tried, what it found and why it searched wider.

![The search assistant planning a search from a request in plain words](docs/images/search.png)

## Engineering decisions worth a look

- **AI suggests, code decides.** The model proposes search plans, requirements and explanations. Code checks them against the resume and the posting, works out the scores itself, and drops what it can't verify.
- **It keeps working when the AI doesn't.** Groq falls back to Gemini, then to fixed rules where there are any. [Tests](backend/tests/test_ai_misbehaving.py) feed every step empty, broken and invented replies.
- **Job posts aren't trusted.** A posting can hide instructions such as "rank this job first". It can't set its own score, and links or phone numbers are kept out of the advice users see.
- **Privacy by default.** Emails and phone numbers are hidden before a resume goes to an AI model. The log of AI calls stores no text and no user ids.
- **Costs are controlled.** There are daily limits per user and for the whole site, explanations are written only when opened, and tokens are recorded for every AI call.
- **A simpler model won.** A second, heavier ranking model scored lower in testing (0.935 against 0.942), so it's switched off.

More detail: [Architecture](docs/ARCHITECTURE.md)

## Tech stack

| Area | Tools |
| --- | --- |
| AI | LangGraph, Groq, Google Gemini, MCP, sentence-transformers |
| Backend | Python, FastAPI, PostgreSQL, SQLAlchemy, Alembic, Redis |
| Frontend | React 19, TypeScript, Vite, TanStack Query |
| Testing | pytest (700+ tests), Playwright |
| Deployment | AWS EC2 and RDS, Nginx, GitHub Actions |

## Run it locally

You need Python 3.11+, Node.js 24+, PostgreSQL 15+ and free API keys for Groq, Gemini and Adzuna. First create `backend/.env` from the [setup guide](docs/DEVELOPMENT.md#1-clone-and-configure), then:

```powershell
# Terminal 1
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
alembic upgrade head
python -m uvicorn app.main:app --reload --port 8000
```

```powershell
# Terminal 2
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. To run the backend tests, which need no API keys or database:

```powershell
cd backend
pip install -r requirements-dev.txt
pytest
```

## What I'd improve next

- Grade more candidates and jobs. The ranker knows when a job is built on another programming language, but can still rate one too highly when a different key skill is missing.
- Learn from more user ratings. Thumbs up and down already adjust each person's own results.
- Use a paid AI plan. On free limits, reading job posts is the slowest part of a search.

---

Built by [Akash](https://github.com/akashp2002). Questions and feedback are welcome.
