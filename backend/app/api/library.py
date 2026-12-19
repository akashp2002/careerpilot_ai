"""
What a user can come back to: their earlier searches, and the jobs they saved.

A search's results already live in the graph's checkpoints; search_runs lists
them, with a short summary so the list doesn't have to read each one. Opening
a search uses the same event stream as running one (see main.py), which
answers with the stored result when nothing is running.

A saved job is a copy taken from the search's results, not from the client,
so it outlives the search and the posting.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.runner import build_session_result, graph_config, summarize
from app.core.accounts import delete_search
from app.core.database import get_db
from app.core.rate_limit import limiter
from app.core.security import get_current_user
from app.models.db_models import MatchFeedback, SavedJob, SearchRun, User

router = APIRouter(prefix="/api", tags=["library"])

MAX_LISTED_SEARCHES = 50
MAX_SAVED_JOBS = 300
SAVED_FIELDS = ("id", "source", "title", "company", "location", "remote", "redirect_url", "posted_at",
                "salary_min", "salary_max", "salary_currency", "match_tier")


def _require_own(session_id: str, user: User) -> None:
    if not session_id.startswith(f"{user.id}:"):
        raise HTTPException(status_code=404, detail="Search not found.")


def _iso(when: datetime | None) -> str | None:
    return when.isoformat() + "Z" if when else None


# ── Searches ──────────────────────────────────────────────────────────────────

@router.get("/searches")
@limiter.limit("60/minute")
async def list_searches(request: Request, db: AsyncSession = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    """The user's searches, the last used first."""
    rows = (await db.scalars(select(SearchRun).where(SearchRun.user_id == current_user.id)
                             .order_by(SearchRun.updated_at.desc()).limit(MAX_LISTED_SEARCHES))).all()
    runner = request.app.state.runner
    listed, filled = [], False
    for row in rows:
        running = runner.is_running(row.session_id)
        summary = row.summary
        if summary is None and not running:
            # From before summaries were stored: read once, then kept.
            # updated_at is set to itself, as this isn't a use of the search
            result = await build_session_result(request.app.state.graph, row.session_id)
            summary = summarize(result) or {}
            await db.execute(update(SearchRun).where(SearchRun.session_id == row.session_id)
                             .values(summary=summary, updated_at=SearchRun.updated_at)
                             .execution_options(synchronize_session=False))
            filled = True
        # Anything else that isn't running was cut off before it had results
        state = "running" if running else row.status if row.status in ("awaiting_review", "completed") else "failed"
        listed.append({"session_id": row.session_id, "status": state, "updated_at": _iso(row.updated_at),
                       **{k: (summary or {}).get(k) for k in ("role", "locations", "good", "total")}})
    if filled:
        await db.commit()
    return listed


@router.get("/searches/{session_id}/ratings")
@limiter.limit("60/minute")
async def search_ratings(request: Request, session_id: str, db: AsyncSession = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """The thumbs up (1) and down (-1) given in a search, by job id."""
    _require_own(session_id, current_user)
    rows = (await db.scalars(select(MatchFeedback).where(
        MatchFeedback.user_id == current_user.id, MatchFeedback.session_id == session_id,
        MatchFeedback.verdict != 0))).all()
    return {row.job_id: row.verdict for row in rows}


@router.delete("/searches/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
async def remove_search(request: Request, session_id: str, db: AsyncSession = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    """Deletes a search and its results. Ratings stay, as later rankings use them."""
    _require_own(session_id, current_user)
    await delete_search(db, session_id, request.app.state.runner)


# ── Saved jobs ────────────────────────────────────────────────────────────────

class SaveJob(BaseModel):
    session_id: str
    job_id: str = Field(max_length=200)


class SavedJobUpdate(BaseModel):
    applied: bool


def _saved(row: SavedJob) -> dict:
    return {"id": row.id, "job": row.job, "saved_at": _iso(row.saved_at), "applied_at": _iso(row.applied_at)}


async def _own_saved(db: AsyncSession, saved_id: int, user: User) -> SavedJob:
    row = await db.scalar(select(SavedJob).where(SavedJob.id == saved_id, SavedJob.user_id == user.id))
    if row is None:
        raise HTTPException(status_code=404, detail="That job isn't in your saved jobs.")
    return row


@router.get("/saved-jobs")
@limiter.limit("60/minute")
async def list_saved_jobs(request: Request, db: AsyncSession = Depends(get_db),
                          current_user: User = Depends(get_current_user)):
    rows = (await db.scalars(select(SavedJob).where(SavedJob.user_id == current_user.id)
                             .order_by(SavedJob.saved_at.desc(), SavedJob.id.desc()))).all()
    return [_saved(row) for row in rows]


@router.post("/saved-jobs")
@limiter.limit("60/minute")
async def save_job(request: Request, payload: SaveJob, db: AsyncSession = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Saves a job from a search's results. Saving it again changes nothing."""
    _require_own(payload.session_id, current_user)

    async def existing():
        return await db.scalar(select(SavedJob).where(SavedJob.user_id == current_user.id,
                                                      SavedJob.job_id == payload.job_id))

    row = await existing()
    if row is not None:
        return _saved(row)
    count = await db.scalar(select(func.count()).select_from(SavedJob).where(SavedJob.user_id == current_user.id))
    if count >= MAX_SAVED_JOBS:
        raise HTTPException(status_code=400,
                            detail=f"You can save up to {MAX_SAVED_JOBS} jobs. Remove some to save more.")
    snapshot = await request.app.state.graph.aget_state(graph_config(payload.session_id))
    ranked = (snapshot.values.get("ranked_jobs") if snapshot else None) or []
    job = next((j for j in ranked if j.get("id") == payload.job_id), None)
    if job is None:
        raise HTTPException(status_code=404, detail="That job isn't in this search's results.")

    user_id = current_user.id
    row = SavedJob(user_id=user_id, job_id=payload.job_id, saved_at=datetime.utcnow(),
                   job={k: job.get(k) for k in SAVED_FIELDS})
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:  # saved a moment ago from another tab
        await db.rollback()
        row = await db.scalar(select(SavedJob).where(SavedJob.user_id == user_id, SavedJob.job_id == payload.job_id))
        if row is None:
            raise HTTPException(status_code=409, detail="Couldn't save that job. Try again.")
        return _saved(row)
    await db.refresh(row)
    return _saved(row)


async def mark_applied(db: AsyncSession, user_id: str, job: dict) -> bool:
    """Puts a job among the applied ones ("already applied" on its card);
    the caller commits. False when the list is full."""
    row = await db.scalar(select(SavedJob).where(SavedJob.user_id == user_id, SavedJob.job_id == job["id"]))
    if row is None:
        count = await db.scalar(select(func.count()).select_from(SavedJob).where(SavedJob.user_id == user_id))
        if count >= MAX_SAVED_JOBS:
            return False
        row = SavedJob(user_id=user_id, job_id=job["id"], saved_at=datetime.utcnow(),
                       job={k: job.get(k) for k in SAVED_FIELDS})
        db.add(row)
    row.applied_at = row.applied_at or datetime.utcnow()
    return True


@router.patch("/saved-jobs/{saved_id}")
@limiter.limit("60/minute")
async def update_saved_job(request: Request, saved_id: int, payload: SavedJobUpdate,
                           db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Marks a saved job as applied to, or takes that back."""
    row = await _own_saved(db, saved_id, current_user)
    if payload.applied != (row.applied_at is not None):
        row.applied_at = datetime.utcnow() if payload.applied else None
        await db.commit()
        await db.refresh(row)
    return _saved(row)


@router.delete("/saved-jobs/{saved_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
async def remove_saved_job(request: Request, saved_id: int, db: AsyncSession = Depends(get_db),
                           current_user: User = Depends(get_current_user)):
    await db.execute(delete(SavedJob).where(SavedJob.id == saved_id, SavedJob.user_id == current_user.id))
    await db.commit()
