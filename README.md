# CareerPilot AI

[![Tests](https://github.com/akashp2002/careerpilot_ai/actions/workflows/e2e.yml/badge.svg)](https://github.com/akashp2002/careerpilot_ai/actions/workflows/e2e.yml)

**An AI agent that finds jobs matching your resume, and shows the proof for each match.**

Describe the job you want in your own words. The agent plans a search, checks live job boards, reads the most promising postings and ranks them against your resume. If the results are weak, it works out why and searches again. Every strength it claims is backed by a quote from your resume that the code has checked.

### [▶ Try the live demo](https://ai-careerpilot.duckdns.org) · [Watch the video](https://youtu.be/57b9VlmswFI?si=M0Cm4hNoRFQi0x9c) · [Architecture](docs/ARCHITECTURE.md)

No sign-up needed: press **Try the live demo** to run a real search with a sample resume. A search usually takes under two minutes.

![A strong job match explained with quotes from the resume, how strong each piece of evidence is, the gaps to close, and a note that one claim that could not be backed up was left out](docs/images/explained-match.png)

## What it does

- **Plans its own search.** It tests job titles on live boards before choosing a plan, and shows what it tried.
- **Fixes weak results.** It finds the main reason jobs missed (too senior, another programming language, too few jobs) and changes the next search to match.
- **Respects your limits.** Must-have skills, minimum pay, places and industries to skip are checked by code, not left to the AI.
- **Explains each match.** You see quotes from your resume, the gaps, and how to close them. Having done something at work counts as proof; having only taken a course doesn't.
- **Learns from you.** Pass on a job and say why, and the reason decides which other jobs move down. It remembers a preference only if you say yes.
- **Understands follow-ups** such as "only remote" or "no fintech", and shows what changed.

## Skills demonstrated

A complete, deployed product: the AI agent, backend, frontend, database and cloud deployment.

| Skill | Where to see it |
| --- | --- |
| **AI agents** | A LangGraph workflow with a tool-calling planner, a step that diagnoses weak results, and a pause for the user's review ([`planner.py`](backend/app/agents/planner.py), [`diagnosis.py`](backend/app/agents/diagnosis.py)) |
| **Reliable AI output** | Invented skills and quotes are caught by code and removed, and weak evidence isn't shown as proof ([`explainer.py`](backend/app/core/explainer.py), [`evidence.py`](backend/app/core/evidence.py)) |
| **AI evaluation** | 330 graded matches for ranking and 48 scenarios for the whole agent. Both run on every push, and a worse score stops the deploy ([`run_ranking_eval.py`](backend/evals/run_ranking_eval.py), [`run_agent_eval.py`](backend/evals/run_agent_eval.py)) |
| **Machine learning** | Embeddings and a ranker with learned weights, tested on candidates left out of training ([`matcher.py`](backend/app/core/matcher.py), [`fit_weights.py`](backend/app/ranking/fit_weights.py)) |
| **Backend** | Async FastAPI and PostgreSQL, live progress, and searches that continue after a server restart ([`runner.py`](backend/app/agents/runner.py)) |
| **Frontend** | React and TypeScript, tested in Chromium, Firefox and WebKit |
| **DevOps** | GitHub Actions deploys to AWS EC2 only after the tests and both evaluations pass |

## Measured results

| What | Before | After |
| --- | --- | --- |
| Ranking quality (NDCG@10, on candidates left out when fitting the weights) | 0.680 | **0.940** |
| Pairs of jobs put in the right order (same candidates) | 89.8% | **98.9%** |
| Agent scenarios that succeeded | 42 of 48 | **47 of 48** |
| Good jobs the agent chose to read, out of 55 per candidate | 6 of 14 | **14 of 14** |
| Weak evidence wrongly shown as proof | 11 of 11 | **0 of 11** |
| Precision of the skills read from job posts | 85% | **94%** |

**How to read these numbers.** The test sets are small: 6 sample candidates and 55 real jobs for ranking, 30 pairs for evidence and 8 postings for reading. The agent scenarios use made-up jobs and recorded AI replies, and some fixes were designed on the same data. The numbers compare versions of the system; they don't promise accuracy for every user. [How they were measured](docs/DEVELOPMENT.md#testing-and-quality-checks)

## How it works

```mermaid
flowchart LR
    You([Your request<br/>and resume]) --> Plan[Agent plans<br/>and tests searches]
    Plan --> Search[Search live<br/>job boards]
    Search --> Pick[Code picks the<br/>best postings to read]
    Pick --> Read[AI reads<br/>each one]
    Read --> Rank[Rank against<br/>your resume]
    Rank --> Check{Enough good<br/>matches?}
    Check -->|"No: find out why, up to 2 times"| Plan
    Check -->|Yes| Review([You review])
    Review -->|"'add Pune', 'only remote'"| Plan
    Review -->|Approve| Done([Apply])
```

Jobs come from Adzuna, RemoteOK and the careers pages of 75 companies. The agent shows its work: what it tried, what it found and why it searched wider.

![The search assistant planning a search from a request in plain words](docs/images/search.png)

## Key engineering decisions

- **AI suggests, code decides.** The model proposes search plans, requirements and explanations. Code checks them against the resume and the posting, works out the scores itself, and drops what it can't verify.
- **It keeps working when the AI doesn't.** Groq falls back to Gemini, then to fixed rules where there are any. Steps someone is waiting for have time limits, so a slow model can't leave the page stuck. [Tests](backend/tests/test_ai_misbehaving.py) feed every step empty, broken and invented replies.
- **Job posts aren't trusted.** A posting can hide instructions such as "rank this job first". It can't set its own score, and links or phone numbers are kept out of the advice users see.
- **Privacy by default.** Emails and phone numbers are hidden before a resume goes to an AI model. The log of AI calls stores no text and no user ids.
- **Costs are controlled.** A free quick score picks which postings the AI reads, and each reading is reused until the posting changes. There are daily limits per user and for the whole site.
- **A simpler model won.** A second, heavier ranking model scored lower in testing (0.935 against 0.942), so it's switched off.

More detail: [Architecture](docs/ARCHITECTURE.md) · [Testing and deployment](docs/DEVELOPMENT.md)

## Tech stack

| Area | Tools |
| --- | --- |
| AI | LangGraph, Groq, Google Gemini, MCP, sentence-transformers |
| Backend | Python, FastAPI, PostgreSQL, SQLAlchemy, Alembic, Redis |
| Frontend | React 19, TypeScript, Vite, TanStack Query |
| Testing | pytest (750+ tests), Playwright |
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

- **More graded data.** More candidates and jobs, graded by more than one person, to test the ranker on people it hasn't seen.
- **Neighbouring jobs.** A few related roles, such as QA for a backend engineer, are still rated too highly.
- **Faster reading.** On free AI limits, reading job posts is the slowest part of a search.

---

Built by [Akash](https://github.com/akashp2002). Questions and feedback are welcome.
