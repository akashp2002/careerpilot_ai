"""
What the app remembers about what a user doesn't want: to see, change, turn
off or delete.

Nothing is saved without the user's yes. A row comes from "Always" on a job
card or from accepting a suggestion; a suggestion they said no to is kept only
so it isn't made again. New searches use the ones that are on
(app/core/avoid.py, `with_saved`).
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.runner import graph_config
from app.core.avoid import LIST_KINDS, company_key, company_suggestions, with_saved
from app.core.currency import preference_currency
from app.core.database import get_db
from app.core.guardrails import MAX_SALARY, detect_prompt_injection, sanitize_text
from app.core.rate_limit import limiter
from app.core.security import get_current_user
from app.core.skills import normalize_skill
from app.models.db_models import User, UserPreference
from app.ranking.votes import load_votes

router = APIRouter(prefix="/api", tags=["preferences"])

MAX_PREFERENCES = 60
MAX_VALUE_LENGTH = 100
MAX_YEARS = 40
ON, OFF, DISMISSED = "on", "off", "dismissed"
Kind = Literal["avoid_location", "avoid_company", "avoid_skill", "avoid_industry", "salary_min", "max_experience"]


class NewPreference(BaseModel):
    kind: Kind
    value: str | int
    # The job it came from, to show where a preference is from
    session_id: str | None = None
    job_id: str | None = Field(default=None, max_length=200)
    # No to a suggestion: don't make it again
    dismissed: bool = False


class PreferenceChange(BaseModel):
    value: str | int | None = None
    on: bool | None = None


def clean_value(kind: str, value: str | int) -> tuple[str, str]:
    """(value, the key that makes it one of a kind); 400 if it can't be used."""
    if kind in LIST_KINDS:
        text = " ".join(sanitize_text(str(value)).split())
        if not text or len(text) > MAX_VALUE_LENGTH or detect_prompt_injection(text):
            raise HTTPException(status_code=400, detail=f"Use a name of up to {MAX_VALUE_LENGTH} characters.")
        if kind == "avoid_skill":
            text = normalize_skill(text) or text
        elif kind == "avoid_industry":
            text = text.lower()
        return text, (company_key(text) if kind == "avoid_company" else "") or text.lower()
    try:
        number = int(value)
    except ValueError:
        raise HTTPException(status_code=400, detail="Use a whole number.")
    low, high = (1, MAX_SALARY) if kind == "salary_min" else (0, MAX_YEARS)
    if not low <= number <= high:
        raise HTTPException(status_code=400, detail=f"Use a number from {low:,} to {high:,}.")
    return str(number), ""  # one minimum pay and one limit on years per user


def _shown(row: UserPreference) -> dict:
    return {"id": row.id, "kind": row.kind, "value": row.value, "currency": row.currency, "on": row.status == ON,
            "from_job": row.from_job, "created_at": row.created_at.isoformat() + "Z"}


async def _rows(db: AsyncSession, user_id: str) -> list[UserPreference]:
    return (await db.scalars(select(UserPreference).where(UserPreference.user_id == user_id)
                             .order_by(UserPreference.created_at.desc(), UserPreference.id.desc()))).all()


async def _own(db: AsyncSession, preference_id: int, user: User) -> UserPreference:
    row = await db.scalar(select(UserPreference).where(UserPreference.id == preference_id,
                                                       UserPreference.user_id == user.id))
    if row is None or row.status == DISMISSED:
        raise HTTPException(status_code=404, detail="That preference isn't saved.")
    return row


async def use_saved(db: AsyncSession, user_id: str, preferences: dict) -> dict:
    """A new search's settings with the user's saved preferences added."""
    rows = [row for row in await _rows(db, user_id) if row.status == ON]
    return with_saved(preferences, [{"id": r.id, "kind": r.kind, "value": r.value, "currency": r.currency} for r in rows])


async def _job(request: Request, payload: NewPreference, user: User) -> dict | None:
    """The job it came from, read from the search and not from the client."""
    if not payload.session_id or not payload.job_id or not payload.session_id.startswith(f"{user.id}:"):
        return None
    snapshot = await request.app.state.graph.aget_state(graph_config(payload.session_id))
    jobs = (snapshot.values.get("ranked_jobs") if snapshot else None) or []
    job = next((j for j in jobs if j.get("id") == payload.job_id), None)
    return {"title": job.get("title"), "company": job.get("company")} if job else None


@router.get("/preferences")
@limiter.limit("60/minute")
async def list_preferences(request: Request, db: AsyncSession = Depends(get_db),
                           current_user: User = Depends(get_current_user)):
    rows = await _rows(db, current_user.id)
    decided = {row.value_key for row in rows if row.kind == "avoid_company"}
    return {"preferences": [_shown(row) for row in rows if row.status != DISMISSED],
            "suggestions": company_suggestions(await load_votes(current_user.id), decided)}


@router.post("/preferences")
@limiter.limit("60/minute")
async def add_preference(request: Request, payload: NewPreference, db: AsyncSession = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """Saves one, or changes the one already there (there is one minimum pay)."""
    value, key = clean_value(payload.kind, payload.value)
    user_id = current_user.id
    from_job = await _job(request, payload, current_user)

    async def existing():
        return await db.scalar(select(UserPreference).where(
            UserPreference.user_id == user_id, UserPreference.kind == payload.kind, UserPreference.value_key == key))

    def fill(row):
        row.value = value
        row.status = DISMISSED if payload.dismissed else ON
        row.from_job = from_job or row.from_job
        row.currency = preference_currency() if payload.kind == "salary_min" else None

    row = await existing()
    if row is None:
        count = await db.scalar(select(func.count()).select_from(UserPreference).where(UserPreference.user_id == user_id))
        if count >= MAX_PREFERENCES:
            raise HTTPException(status_code=400, detail="That's a lot of preferences. Delete some to save more.")
        row = UserPreference(user_id=user_id, kind=payload.kind, value_key=key, created_at=datetime.utcnow())
        db.add(row)
    fill(row)
    try:
        await db.commit()
    except IntegrityError:  # saved a moment ago from another tab
        await db.rollback()
        row = await existing()
        if row is None:
            raise HTTPException(status_code=409, detail="Couldn't save that. Try again.")
        fill(row)
        await db.commit()
    await db.refresh(row)
    return _shown(row)


@router.patch("/preferences/{preference_id}")
@limiter.limit("60/minute")
async def change_preference(request: Request, preference_id: int, payload: PreferenceChange,
                            db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = await _own(db, preference_id, current_user)
    if payload.value is not None:
        row.value, row.value_key = clean_value(row.kind, payload.value)
    if payload.on is not None:
        row.status = ON if payload.on else OFF
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status_code=409, detail="You already have that one.")
    await db.refresh(row)
    return _shown(row)


@router.delete("/preferences/{preference_id}", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("60/minute")
async def delete_preference(request: Request, preference_id: int, db: AsyncSession = Depends(get_db),
                            current_user: User = Depends(get_current_user)):
    await db.execute(delete(UserPreference).where(UserPreference.id == preference_id,
                                                  UserPreference.user_id == current_user.id))
    await db.commit()
