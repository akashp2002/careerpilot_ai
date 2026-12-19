"""
A user's thumbs up/down on ranked jobs, read back for ranking.

Each vote is stored with a snapshot of the job (title, company, skills), so
later searches can tell which new jobs resemble ones the user liked or
passed on. See app/core/matcher.py, `personal_adjustments`.
"""

import asyncio
import logging

from sqlalchemy import select

logger = logging.getLogger(__name__)

MAX_VOTES = 60          # the most recent ones; older taste counts less anyway
LOAD_TIMEOUT_SECONDS = 3


def user_of_session(session_id: str) -> str | None:
    """Session ids are "<user_id>:<uuid>"."""
    user_id, sep, _ = (session_id or "").partition(":")
    return user_id if sep and user_id else None


def job_snapshot(job: dict) -> dict:
    """What a vote remembers about the job."""
    return {
        "id": job.get("id"),
        "title": job.get("title"),
        "company": job.get("company"),
        "location": job.get("location"),
        "remote": bool(job.get("remote")),
        "required_skills": (job.get("required_skills") or [])[:12],
        "preferred_skills": (job.get("preferred_skills") or [])[:8],
        "key_responsibilities": (job.get("key_responsibilities") or [])[:4],
    }


async def _query(user_id: str) -> list[dict]:
    from app.core.database import AsyncSessionLocal
    from app.models.db_models import MatchFeedback

    async with AsyncSessionLocal() as session:
        rows = (await session.scalars(
            select(MatchFeedback)
            .where(MatchFeedback.user_id == user_id, MatchFeedback.verdict != 0)
            .order_by(MatchFeedback.updated_at.desc())
            .limit(MAX_VOTES)
        )).all()
    return [{"job_id": row.job_id, "session_id": row.session_id, "verdict": row.verdict, "job": row.job,
             "reason": row.reason, "detail": row.reason_detail}
            for row in rows if row.job]


async def load_votes(user_id: str) -> list[dict]:
    """The user's recent votes; none if the database is slow or down (ranking
    then works as it would without them)."""
    try:
        return await asyncio.wait_for(_query(user_id), LOAD_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Couldn't load ranking votes: %r", e)
        return []
