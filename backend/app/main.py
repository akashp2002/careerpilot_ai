import asyncio
import io
import json
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager
from typing import Optional

if sys.platform == "win32":
    # psycopg's async mode needs a selector event loop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# pyrefly: ignore [missing-import]
import pdfplumber
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
# pyrefly: ignore [missing-import]
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel
# pyrefly: ignore [missing-import]
from slowapi import _rate_limit_exceeded_handler
# pyrefly: ignore [missing-import]
from slowapi.errors import RateLimitExceeded
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.graph import build_graph
from app.agents.runner import RunInProgressError, SearchRunner, graph_config
from app.agents.state import GraphState
from app.api.auth import router as auth_router
from app.core.currency import preference_currency
from app.core.database import get_db
from app.core.guardrails import (
    validate_pdf_pages,
    validate_pdf_size,
    validate_resume_text,
    validate_search_inputs,
)
from app.core.job_cache import close_cache
from app.core.matcher import get_model
from app.core.parser import parse_resume_text
from app.core.rate_limit import limiter
from app.core.security import get_current_user
from app.core.verifier import verify_resume
from app.mcp_servers.job_board_server import close_http_client
from app.models.db_models import CandidateProfile, User
from app.models.resume import JobSearchRequest, VerifiedResume

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# The in-process MCP server logs every tool call at INFO; keep it quiet.
logging.getLogger("mcp.server.lowlevel.server").setLevel(logging.WARNING)
logger = logging.getLogger("careerpilot")

LANGGRAPH_DB_URL = os.getenv("DATABASE_URL", "").replace("+asyncpg", "")
# How many searches may run their graph at the same time. Each one embeds
# jobs on the CPU and makes many LLM calls, so keep this low on small
# instances; extra searches wait in line and show "waiting" progress.
MAX_CONCURRENT_SEARCH_RUNS = int(os.getenv("MAX_CONCURRENT_SEARCH_RUNS", "2"))
SSE_HEARTBEAT_SECONDS = 15


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load the embedding model in the background: startup (and /health)
    # isn't held up, and the first search no longer pays the load time
    # unless it arrives within the first few seconds.
    model_warmup = asyncio.create_task(asyncio.to_thread(get_model))

    # A connection pool instead of one shared connection: concurrent
    # searches don't queue on a single connection, and a dropped
    # connection is replaced instead of breaking every later search.
    async with AsyncConnectionPool(
        conninfo=LANGGRAPH_DB_URL,
        min_size=1,
        max_size=5,
        open=False,
        check=AsyncConnectionPool.check_connection,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    ) as pool:
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        app.state.graph = build_graph(checkpointer)
        app.state.runner = SearchRunner(app.state.graph, MAX_CONCURRENT_SEARCH_RUNS)
        try:
            yield
        finally:
            await app.state.runner.shutdown()
            model_warmup.cancel()
            await close_http_client()
            await close_cache()


app = FastAPI(title="CareerPilot AI", lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.include_router(auth_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173",
        ).split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check():
    return {"status": "ok"}


# ── Profile & resume ──────────────────────────────────────────────────────────

@app.get("/api/profile/status")
async def get_profile_status(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    profile = await db.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == current_user.id)
    )
    if profile is None:
        return {"has_profile": False}
    return {
        "has_profile": True,
        "name": profile.basics.get("name") if profile.basics else None,
        "skills": (profile.skills or [])[:8],
        "experience_count": len(profile.experience) if profile.experience else 0,
    }


def _extract_pdf_text(contents: bytes) -> str:
    """CPU-bound PDF text extraction; run it in a worker thread.

    Reads from memory: the uploaded file is never written to disk, so
    resumes aren't left behind on the server.
    """
    text_parts = []
    with pdfplumber.open(io.BytesIO(contents)) as pdf:
        validate_pdf_pages(len(pdf.pages))
        for page in pdf.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
    return "\n".join(text_parts)


@app.post("/api/resume/upload", response_model=VerifiedResume)
@limiter.limit("10/minute")
async def upload_resume(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

    contents = await file.read()
    validate_pdf_size(contents)

    raw_text = await asyncio.to_thread(_extract_pdf_text, contents)
    raw_text = validate_resume_text(raw_text)

    try:
        parsed = await parse_resume_text(raw_text)
    except ValueError:
        logger.exception("Resume parsing failed for user %s", current_user.id)
        raise HTTPException(
            status_code=502,
            detail="We couldn't read that resume right now. Please try again in a moment.",
        )

    verified = verify_resume(parsed)

    profile = await db.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == current_user.id)
    )
    if profile is None:
        profile = CandidateProfile(user_id=current_user.id)
        db.add(profile)

    profile.basics = parsed.basics.model_dump()
    profile.skills = parsed.skills
    profile.experience = [exp.model_dump() for exp in parsed.experience]
    profile.education = [edu.model_dump() for edu in parsed.education]
    profile.projects = [proj.model_dump() for proj in parsed.projects]
    profile.raw_text = parsed.raw_text
    profile.verification_flags = [flag.model_dump() for flag in verified.flags]
    profile.flagged_count = verified.flagged_count

    await db.commit()
    return verified


# ── Job search sessions ───────────────────────────────────────────────────────
#
# Searches run in the background (see app/agents/runner.py):
#   POST /api/jobs/search                       start a search   -> session_id
#   POST /api/jobs/resume                       approve / refine -> session_id
#   GET  /api/jobs/sessions/{session_id}/events progress + result (SSE)


class SearchStarted(BaseModel):
    session_id: str


class PreferenceUpdate(BaseModel):
    role: Optional[str] = None
    locations: Optional[list[str]] = None
    salary_min: Optional[int] = None
    salary_max: Optional[int] = None
    remote_ok: Optional[bool] = None


class JobResumeRequest(BaseModel):
    session_id: str
    approved: bool
    updated_preferences: Optional[PreferenceUpdate] = None


def _require_own_session(session_id: str, user: User) -> None:
    # Session ids are "<user_id>:<uuid>". Answer 404 rather than 403 so the
    # response doesn't reveal whether another user's session exists.
    if not session_id.startswith(f"{user.id}:"):
        raise HTTPException(status_code=404, detail="Search session not found.")


def _start_run(session_id: str, graph_input) -> None:
    try:
        app.state.runner.start(session_id, graph_input)
    except RunInProgressError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This search is still running. Wait for it to finish.",
        )


@app.post("/api/jobs/search", response_model=SearchStarted, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("5/minute")
async def start_job_search(
    request: Request,
    payload: JobSearchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    validate_search_inputs(payload.role, payload.locations, payload.salary_min, payload.salary_max)

    profile_row = await db.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == current_user.id)
    )
    if profile_row is None:
        raise HTTPException(status_code=404, detail="Upload a resume before searching for jobs.")

    initial_state: GraphState = {
        "candidate_profile": {
            "basics": profile_row.basics,
            "skills": profile_row.skills,
            "experience": profile_row.experience,
            "education": profile_row.education,
            "projects": profile_row.projects,
        },
        "preferences": {
            "role": payload.role,
            "locations": payload.locations,
            "salary_min": payload.salary_min,
            "salary_max": payload.salary_max,
            "remote_ok": payload.remote_ok,
            # what the salary numbers above are in; job cards show each
            # job's own currency, and the filter only compares like with like
            "salary_currency": preference_currency(),
        },
        "raw_listings": [],
        "analyzed_jobs": [],
        "ranked_jobs": [],
        "explanations": {},
        "iteration": 0,
        "user_feedback": None,
    }

    session_id = f"{current_user.id}:{uuid.uuid4()}"
    _start_run(session_id, initial_state)
    return {"session_id": session_id}


@app.post("/api/jobs/resume", response_model=SearchStarted, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("10/minute")
async def resume_job_search(
    request: Request,
    payload: JobResumeRequest,
    current_user: User = Depends(get_current_user),
):
    _require_own_session(payload.session_id, current_user)

    runner: SearchRunner = app.state.runner
    if runner.is_running(payload.session_id):
        raise HTTPException(status_code=409, detail="This search is still running. Wait for it to finish.")

    snapshot = await app.state.graph.aget_state(graph_config(payload.session_id))
    if not snapshot or not any(task.interrupts for task in snapshot.tasks):
        raise HTTPException(
            status_code=404,
            detail="No search is waiting for your review. It may have expired or already been approved.",
        )

    resume_payload: dict = {"approved": payload.approved}
    if not payload.approved and payload.updated_preferences:
        updates = payload.updated_preferences.model_dump(exclude_none=True)
        # Validate the preferences the graph will actually use, with the
        # same rules as a new search.
        merged = {**(snapshot.values.get("preferences") or {}), **updates}
        validate_search_inputs(
            merged.get("role", ""),
            merged.get("locations") or [],
            merged.get("salary_min"),
            merged.get("salary_max"),
        )
        resume_payload["updated_preferences"] = updates

    _start_run(payload.session_id, Command(resume=resume_payload))
    return {"session_id": payload.session_id}


@app.get("/api/jobs/sessions/{session_id}/events")
@limiter.limit("60/minute")
async def stream_session_events(
    request: Request,
    session_id: str,
    current_user: User = Depends(get_current_user),
):
    """Server-sent events: `progress` events, then one `complete` or `error`.

    Safe to reconnect: the stream replays the run's events from the start,
    or returns the stored result if the run already finished.
    """
    _require_own_session(session_id, current_user)
    runner: SearchRunner = app.state.runner

    async def event_stream():
        async for event in runner.subscribe(session_id, heartbeat_seconds=SSE_HEARTBEAT_SECONDS):
            if event is None:
                yield ": keep-alive\n\n"  # SSE comment; stops proxies timing out
            else:
                yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # tell Nginx to pass events through immediately
        },
    )
