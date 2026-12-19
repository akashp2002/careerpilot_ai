import asyncio
import json
import logging
import os
import sys
import uuid
from contextlib import asynccontextmanager
from typing import Annotated, Literal, Optional

if sys.platform == "win32":
    # psycopg's async mode needs a selector event loop on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
# pyrefly: ignore [missing-import]
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel, Field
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
from app.api.library import mark_applied
from app.api.library import router as library_router
from app.api.preferences import router as preferences_router
from app.api.preferences import use_saved
from app.core import ai_log, health, usage
from app.core.avoid import APPLIED, lifted_by, offer_for, places_left
from app.core.currency import preference_currency
from app.core.logging_config import configure_logging
from app.core.database import AsyncSessionLocal, get_db
from app.core.guardrails import sanitize_text, validate_pdf_size, validate_search_inputs
from app.core.job_cache import close_cache
from app.core.explanation_runs import ExplanationRuns
from app.core.explanation_runs import cache_key as explanation_cache_key
from app.core.explanation_runs import get_cached as get_cached_explanation
from app.demo.guests import charge, check_allowance, guest_cleanup_loop
from app.agents.history import iteration_changes
from app.agents.run_store import RunStore, resume_interrupted
from app.core.refine_tool import refine_with_tool
from app.ranking.votes import job_snapshot
from app.core.matcher import warm_up as warm_up_ranking_models
from app.core.parser import PARSER_VERSION
from app.core.rate_limit import limiter
from app.core.security import get_current_user
from app.core.resume_intake import analyze_resume, read_resume_file
from app.ingestion.company_boards import sync_loop as company_board_sync_loop
from app.core.search_intent import (
    MAX_MESSAGE_CHARS,
    IntentError,
    interpret_new_search,
    interpret_refinement,
)
from app.mcp_servers.job_board_server import close_http_client
from app.models.db_models import CandidateProfile, MatchFeedback, User
from app.models.resume import JobSearchRequest, ParsedResume, VerificationFlag, VerifiedResume

load_dotenv()

configure_logging()
logger = logging.getLogger("careerpilot")

LANGGRAPH_DB_URL = os.getenv("DATABASE_URL", "").replace("+asyncpg", "")
# How many searches may run their graph at the same time. Each one embeds
# jobs on the CPU and makes many LLM calls, so keep this low on small
# instances; extra searches wait in line and show "waiting" progress.
MAX_CONCURRENT_SEARCH_RUNS = int(os.getenv("MAX_CONCURRENT_SEARCH_RUNS", "2"))
SSE_HEARTBEAT_SECONDS = 15


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Load the embedding and re-ranking models in the background: startup
    # (and /health) isn't held up, and the first search no longer pays the
    # load time unless it arrives within the first few seconds.
    model_warmup = asyncio.create_task(asyncio.to_thread(warm_up_ranking_models))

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
        run_store = RunStore()
        app.state.runner = SearchRunner(app.state.graph, MAX_CONCURRENT_SEARCH_RUNS, store=run_store)
        # Searches a restart (a deploy) cut off continue from their last checkpoint
        await resume_interrupted(app.state.runner, run_store)
        app.state.explanations = ExplanationRuns()
        # Refreshes the company job-board index daily (off for tests and CI)
        board_sync = (
            asyncio.create_task(company_board_sync_loop())
            if os.getenv("COMPANY_BOARD_SYNC", "on").lower() not in ("off", "0", "false")
            else None
        )
        # Deletes demo guests (and what they made) after 24 hours
        guest_cleanup = asyncio.create_task(guest_cleanup_loop(AsyncSessionLocal, checkpointer))
        ai_records = asyncio.create_task(ai_log.save_loop(AsyncSessionLocal))
        try:
            yield
        finally:
            guest_cleanup.cancel()
            if board_sync:
                board_sync.cancel()
            await app.state.runner.shutdown()
            await app.state.explanations.shutdown()
            ai_records.cancel()
            await asyncio.gather(ai_records, return_exceptions=True)  # puts back anything it was saving
            try:
                await ai_log.save(AsyncSessionLocal)
            except Exception as e:
                logger.warning("Couldn't save the last AI call records: %s", type(e).__name__)
            model_warmup.cancel()
            await close_http_client()
            await close_cache()


app = FastAPI(title="CareerPilot AI", lifespan=lifespan)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.include_router(auth_router)
app.include_router(library_router)
app.include_router(preferences_router)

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


@app.api_route("/health", methods=["GET", "HEAD"])  # some uptime monitors send HEAD
async def health_check():
    """503 when the database can't be reached, as nothing works without it."""
    if await health.database.ok():
        return {"status": "ok"}
    return JSONResponse({"status": "unavailable"}, status_code=status.HTTP_503_SERVICE_UNAVAILABLE)


# ── Profile & resume ──────────────────────────────────────────────────────────

MAX_PROFILE_ISSUES = 15


def _stored_flags(profile: CandidateProfile) -> list[dict]:
    """Verification flags, including ones saved before statuses existed."""
    flags = []
    for flag in profile.verification_flags or []:
        status = flag.get("status") or ("unverified" if flag.get("flagged") else "verified")
        flags.append({**flag, "status": status, "label": flag.get("label") or flag.get("field_path", "")})
    return flags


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

    skills = profile.skills or []
    sources = profile.skill_sources or {}
    flags = _stored_flags(profile)
    issues = sorted(
        (f for f in flags if f["status"] != "verified"),
        key=lambda f: 0 if f["status"] == "unverified" else 1,
    )
    return {
        "has_profile": True,
        "name": profile.basics.get("name") if profile.basics else None,
        "skills": skills[:8],
        "skill_count": len(skills),
        # skills found in projects/experience but not in the skills section
        "extra_skill_count": sum(1 for s in skills if sources.get(s) and "Skills section" not in sources[s]),
        "experience_count": len(profile.experience) if profile.experience else 0,
        "check": {
            "checked_count": len(flags),
            "flagged_count": sum(f["status"] == "unverified" for f in flags),
            "partial_count": sum(f["status"] == "partial" for f in flags),
            "issues": [
                {"label": f["label"], "value": f.get("value", ""), "status": f["status"], "evidence": f.get("evidence")}
                for f in issues[:MAX_PROFILE_ISSUES]
            ],
        },
        "warnings": profile.intake_warnings or [],
    }


def _profile_result(profile: CandidateProfile, warnings: list[str], source_format: str) -> VerifiedResume:
    flags = [VerificationFlag(**f) for f in profile.verification_flags or []]
    return VerifiedResume(
        parsed=ParsedResume(
            basics=profile.basics, skills=profile.skills, experience=profile.experience,
            education=profile.education, projects=profile.projects, raw_text=profile.raw_text,
        ),
        flags=flags,
        flagged_count=profile.flagged_count,
        partial_count=profile.partial_count or 0,
        skill_sources=profile.skill_sources or {},
        warnings=warnings,
        source_format=source_format,
        reused=True,
    )


@app.post("/api/resume/upload", response_model=VerifiedResume)
@limiter.limit("10/minute")
async def upload_resume(
    request: Request,
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PDF or .docx resume -> verified profile (see app/core/resume_intake.py)."""
    contents = await file.read()
    validate_pdf_size(contents)
    resume = await read_resume_file(contents)

    profile = await db.scalar(
        select(CandidateProfile).where(CandidateProfile.user_id == current_user.id)
    )

    # The same resume again, read by the same parser: nothing would change,
    # so skip the LLM call.
    if (
        profile is not None
        and profile.text_sha256 == resume.fingerprint
        and profile.parser_version == PARSER_VERSION
    ):
        profile.intake_warnings = resume.warnings
        await db.commit()
        return _profile_result(profile, resume.warnings, resume.source_format)

    await charge(db, current_user, "upload")
    try:
        verified = await analyze_resume(resume)
    except ValueError:
        logger.exception("Resume parsing failed for user %s", current_user.id)
        raise HTTPException(
            status_code=502,
            detail="We couldn't read that resume right now. Please try again in a moment.",
        )

    if profile is None:
        profile = CandidateProfile(user_id=current_user.id)
        db.add(profile)

    parsed = verified.parsed
    profile.basics = parsed.basics.model_dump()
    profile.skills = parsed.skills
    profile.experience = [exp.model_dump() for exp in parsed.experience]
    profile.education = [edu.model_dump() for edu in parsed.education]
    profile.projects = [proj.model_dump() for proj in parsed.projects]
    profile.raw_text = parsed.raw_text
    profile.verification_flags = [flag.model_dump() for flag in verified.flags]
    profile.flagged_count = verified.flagged_count
    profile.partial_count = verified.partial_count
    profile.skill_sources = verified.skill_sources
    profile.intake_warnings = verified.warnings
    profile.source_format = verified.source_format
    profile.text_sha256 = resume.fingerprint
    profile.parser_version = PARSER_VERSION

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
    seniority: Optional[str] = None
    must_have_skills: Optional[list[str]] = None
    nice_to_have_skills: Optional[list[str]] = None
    exclude: Optional[list[str]] = None
    avoid_industries: Optional[list[Annotated[str, Field(max_length=60)]]] = Field(default=None, max_length=20)
    prefer_remote: Optional[bool] = None
    avoid_locations: Optional[list[Annotated[str, Field(max_length=100)]]] = Field(default=None, max_length=60)
    avoid_companies: Optional[list[Annotated[str, Field(max_length=200)]]] = Field(default=None, max_length=60)
    avoid_skills: Optional[list[Annotated[str, Field(max_length=100)]]] = Field(default=None, max_length=60)
    # -1 takes the limit away (None means "not changed")
    max_experience_years: Optional[int] = Field(default=None, ge=-1, le=40)


class JobResumeRequest(BaseModel):
    session_id: str
    approved: bool
    updated_preferences: Optional[PreferenceUpdate] = None
    # A refinement in the user's own words ("only remote", "add Hyderabad")
    message: Optional[str] = Field(default=None, max_length=MAX_MESSAGE_CHARS)
    # Re-rank the jobs found with the user's thumbs up/down (no new search)
    rerank: bool = False


class ResumeStarted(BaseModel):
    """`session_id` when the search continues; `reply` says what changed, or
    asks a question when the message couldn't be applied (no session_id)."""
    session_id: Optional[str] = None
    reply: Optional[str] = None


class MatchFeedbackRequest(BaseModel):
    session_id: str
    job_id: str = Field(max_length=200)
    # 1 thumbs up, -1 thumbs down, 0 takes the vote back
    verdict: Literal[-1, 0, 1]
    # With a thumbs down, if they say: why, and for a technology which one
    reason: Optional[Literal["not_a_match", "wrong_technology", "pay", "location", "experience", "company",
                             "industry", "applied"]] = None
    detail: Optional[str] = Field(default=None, max_length=100)


class MatchFeedbackSaved(BaseModel):
    """`offer`: a setting that would keep such jobs away, if they want it."""
    offer: Optional[dict] = None
    applied: bool = False  # it's now among their applied jobs


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=MAX_MESSAGE_CHARS * 2)


class JobChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    history: list[ChatTurn] = Field(default_factory=list, max_length=12)


class JobChatResponse(BaseModel):
    type: Literal["clarify", "search_started"]
    reply: str
    session_id: Optional[str] = None
    preferences: Optional[dict] = None


def _candidate_profile(profile_row: CandidateProfile) -> dict:
    return {
        "basics": profile_row.basics,
        "skills": profile_row.skills,
        "experience": profile_row.experience,
        "education": profile_row.education,
        "projects": profile_row.projects,
    }


def _initial_state(profile_row: CandidateProfile, preferences: dict) -> GraphState:
    return {
        "candidate_profile": _candidate_profile(profile_row),
        "preferences": preferences,
        "plan": {},
        "search_round": 0,
        "seen_listing_keys": [],
        "search_log": [],
        "raw_listings": [],
        "pending_listings": [],
        "analyzed_jobs": [],
        "ranked_jobs": [],
        "explanations": {},
        "iteration": 0,
        "user_feedback": None,
    }


async def _require_profile(db: AsyncSession, user: User) -> CandidateProfile:
    profile_row = await db.scalar(select(CandidateProfile).where(CandidateProfile.user_id == user.id))
    if profile_row is None:
        raise HTTPException(status_code=404, detail="Upload a resume before searching for jobs.")
    return profile_row


INTENT_FAILED = "I couldn't work that out just now. Please try again in a moment."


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
    profile_row = await _require_profile(db, current_user)
    await charge(db, current_user, "search")

    preferences = {
        "role": payload.role,
        "locations": payload.locations,
        "salary_min": payload.salary_min,
        "salary_max": payload.salary_max,
        "remote_ok": payload.remote_ok,
        # what the salary numbers above are in; job cards show each
        # job's own currency, and the filter only compares like with like
        "salary_currency": preference_currency(),
    }
    preferences = await use_saved(db, current_user.id, preferences)
    session_id = f"{current_user.id}:{uuid.uuid4()}"
    _start_run(session_id, _initial_state(profile_row, preferences))
    return {"session_id": session_id}


@app.post("/api/jobs/chat", response_model=JobChatResponse)
@limiter.limit("8/minute")
async def job_search_chat(
    request: Request,
    payload: JobChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Starts a search from a request in the user's own words.

    Answers with a question instead when the role or the place is missing
    and the resume doesn't answer it. The client sends the conversation so
    far, so the answer to that question is read in context.
    """
    profile_row = await _require_profile(db, current_user)
    # Before the model call; the search is counted once it starts
    await check_allowance(db, current_user, "search")
    await usage.take(db, current_user, "message")
    try:
        intent = await interpret_new_search(
            payload.message,
            [turn.model_dump() for turn in payload.history],
            _candidate_profile(profile_row),
            preference_currency(),
        )
    except IntentError as e:
        if str(e) == "empty message":
            raise HTTPException(status_code=400, detail="Tell me what kind of job you're looking for.")
        raise HTTPException(status_code=502, detail=INTENT_FAILED)

    if intent.action == "clarify":
        return {"type": "clarify", "reply": intent.reply}

    preferences = intent.preferences
    validate_search_inputs(preferences["role"], preferences["locations"], preferences.get("salary_min"), None)
    await charge(db, current_user, "search")
    preferences = await use_saved(db, current_user.id, preferences)
    session_id = f"{current_user.id}:{uuid.uuid4()}"
    _start_run(session_id, _initial_state(profile_row, preferences))
    return {
        "type": "search_started",
        "reply": intent.reply + (" I'm using your saved preferences too." if preferences.get("remembered") else ""),
        "session_id": session_id,
        "preferences": {k: v for k, v in preferences.items() if k != "query"},
    }


@app.post("/api/jobs/resume", response_model=ResumeStarted, status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("10/minute")
async def resume_job_search(
    request: Request,
    payload: JobResumeRequest,
    db: AsyncSession = Depends(get_db),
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
    reply = None
    updates: dict = {}
    # Refining or re-ranking runs the graph again, which counts as a search,
    # but only once it starts: a question back or a failure costs nothing
    runs_again = not payload.approved and bool(payload.rerank or payload.message or payload.updated_preferences)
    if runs_again:
        await check_allowance(db, current_user, "search")
    if not payload.approved and payload.rerank and not payload.message and not payload.updated_preferences:
        await charge(db, current_user, "search")
        _start_run(payload.session_id, Command(resume={"approved": False, "rerank": True}))
        return {"session_id": payload.session_id, "reply": "Re-ranking with your ratings."}

    if not payload.approved and payload.message:
        values = snapshot.values
        current = values.get("preferences") or {}
        args = (payload.message, current, values.get("candidate_profile") or {},
                current.get("salary_currency") or preference_currency())
        await usage.take(db, current_user, "message")
        try:
            # A typed tool call first; the structured-output refinement if it fails
            try:
                intent, updates = await refine_with_tool(*args, values.get("ranked_jobs") or [])
            except IntentError:
                intent, updates = await interpret_refinement(*args)
        except IntentError:
            raise HTTPException(status_code=502, detail=INTENT_FAILED)
        if not updates:
            return {"reply": intent.reply}  # a question back; nothing resumed
        reply = intent.reply
        resume_payload["message"] = payload.message
    elif not payload.approved and payload.updated_preferences:
        updates = payload.updated_preferences.model_dump(exclude_none=True)
        if updates.get("max_experience_years") == -1:
            updates["max_experience_years"] = None
        if updates.get("avoid_locations") and not places_left(
                {**(snapshot.values.get("preferences") or {}), **updates}, updates["avoid_locations"]):
            raise HTTPException(status_code=400, detail="That skips every place this search looks in. "
                                                        "Refine the search to look somewhere else.")

    if updates:
        updates.update(lifted_by(updates, snapshot.values.get("preferences") or {}))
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

    if runs_again:
        await charge(db, current_user, "search")
    _start_run(payload.session_id, Command(resume=resume_payload))
    return {"session_id": payload.session_id, "reply": reply}


@app.post("/api/jobs/feedback", response_model=MatchFeedbackSaved)
@limiter.limit("60/minute")
async def rate_match(
    request: Request,
    payload: MatchFeedbackRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Thumbs up or down on a ranked job. Stored with the signals it was
    ranked on and what the job was (taken from the search, not from the
    client): the next ranking moves jobs like it up or down for this user
    (POST /api/jobs/resume with rerank re-ranks this search right away), and
    the ranking weights can be refitted from real judgements.

    A thumbs down can come with a reason, which decides what it says about
    other jobs; the answer may offer a setting to go with it, which is only
    used if the user accepts."""
    _require_own_session(payload.session_id, current_user)
    snapshot = await app.state.graph.aget_state(graph_config(payload.session_id))
    ranked = (snapshot.values.get("ranked_jobs") if snapshot else None) or []
    job = next((j for j in ranked if j.get("id") == payload.job_id), None)
    if job is None:
        raise HTTPException(status_code=404, detail="That job isn't in this search's results.")

    existing = await db.scalar(select(MatchFeedback).where(
        MatchFeedback.user_id == current_user.id,
        MatchFeedback.session_id == payload.session_id,
        MatchFeedback.job_id == payload.job_id,
    ))
    reason = payload.reason if payload.verdict < 0 else None
    detail = (" ".join(sanitize_text(payload.detail or "").split()) or None) if reason else None
    if existing is None:
        db.add(MatchFeedback(
            user_id=current_user.id, session_id=payload.session_id, job_id=payload.job_id,
            verdict=payload.verdict, tier=job.get("match_tier"), score=job.get("match_score"),
            signals=job.get("ranking_signals"), job=job_snapshot(job), reason=reason, reason_detail=detail,
        ))
    else:
        existing.verdict, existing.reason, existing.reason_detail = payload.verdict, reason, detail
        existing.job = existing.job or job_snapshot(job)
    applied = reason == APPLIED and await mark_applied(db, current_user.id, job)
    await db.commit()
    return {"offer": offer_for(reason, job, snapshot.values.get("preferences") or {}), "applied": applied}


@app.get("/api/jobs/sessions/{session_id}/jobs/{job_id}/explanation")
@limiter.limit("30/minute")
async def stream_job_explanation(
    request: Request,
    session_id: str,
    job_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Server-sent events explaining one ranked job, with resume quotes.

    `strength`, `gap` and `verdict` events arrive as each claim is written
    and verified, then one `complete` event with the whole explanation (or an
    `error`). Generated when a job card is first opened, then cached by job
    and resume version, so reopening it is free.
    """
    _require_own_session(session_id, current_user)
    snapshot = await app.state.graph.aget_state(graph_config(session_id))
    values = snapshot.values if snapshot else {}
    job = next((j for j in values.get("ranked_jobs") or [] if j.get("id") == job_id), None)
    if job is None:
        raise HTTPException(status_code=404, detail="That job isn't in this search's results.")
    profile = values.get("candidate_profile") or {}
    if not await get_cached_explanation(explanation_cache_key(job, profile)):
        await charge(db, current_user, "explanation")  # reopening a cached one is free

    async def event_stream():
        async for event in app.state.explanations.stream(job, profile):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/jobs/sessions/{session_id}/changes")
@limiter.limit("30/minute")
async def session_changes(
    request: Request,
    session_id: str,
    from_iteration: Optional[int] = Query(default=None, alias="from", ge=0),
    to_iteration: Optional[int] = Query(default=None, alias="to", ge=0),
    current_user: User = Depends(get_current_user),
):
    """What changed between two review rounds of a search (by default the
    last two), read from the graph's checkpoint history: the settings that
    changed, and the jobs that are new, dropped out, or moved."""
    _require_own_session(session_id, current_user)
    if app.state.runner.is_running(session_id):
        raise HTTPException(status_code=409, detail="The search is still running.")
    return await iteration_changes(app.state.graph, session_id, from_iteration, to_iteration)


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
