"""
What each user, and the whole site, can use in a day.

Searches, explanations, resume uploads and chat messages all spend the shared
Groq and Adzuna quotas. Without a ceiling, one account could use up
everyone's. Demo guests have their own, smaller allowance on top of this (see
app/demo/guests.py); both count towards the site's total.

    DAILY_SEARCHES_PER_USER       DAILY_SEARCHES_SITE
    DAILY_EXPLANATIONS_PER_USER   DAILY_EXPLANATIONS_SITE
    DAILY_UPLOADS_PER_USER        DAILY_UPLOADS_SITE
    DAILY_MESSAGES_PER_USER       DAILY_MESSAGES_SITE

Counts are kept per day in usage_counters and increased by one conditional
statement, so two requests at once can't both take the last one. The site's
count isn't tied to any account: deleting one doesn't give anything back.
"""

import logging
import os
from datetime import date, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.models.db_models import UsageCounter, User

logger = logging.getLogger(__name__)

SITE = "site"
DAY_STARTS = timedelta(hours=5, minutes=30)  # a new day starts at midnight in India
KEEP_DAYS = 7


def _limit(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


USER_LIMITS = {
    "search": _limit("DAILY_SEARCHES_PER_USER", 20),
    "explanation": _limit("DAILY_EXPLANATIONS_PER_USER", 50),
    "upload": _limit("DAILY_UPLOADS_PER_USER", 10),
    "message": _limit("DAILY_MESSAGES_PER_USER", 60),
}
SITE_LIMITS = {
    "search": _limit("DAILY_SEARCHES_SITE", 200),
    "explanation": _limit("DAILY_EXPLANATIONS_SITE", 500),
    "upload": _limit("DAILY_UPLOADS_SITE", 100),
    "message": _limit("DAILY_MESSAGES_SITE", 600),
}
NAMES = {"search": "searches and refinements", "explanation": "new match explanations", "upload": "resume uploads",
         "message": "chat messages"}
SITE_MESSAGE = "CareerPilot has been very busy and has reached its limit for today. Please try again tomorrow."


def user_message(action: str) -> str:
    return f"You've used today's {USER_LIMITS[action]} {NAMES[action]}. You can carry on tomorrow."


def today() -> date:
    return (datetime.utcnow() + DAY_STARTS).date()


async def _add_one(db, owner: str, action: str, limit: int) -> bool:
    """Counts one more, unless that would pass the limit."""
    if limit <= 0:
        return False
    taken = await db.execute(
        insert(UsageCounter).values(owner=owner, day=today(), action=action, count=1)
        .on_conflict_do_update(
            index_elements=[UsageCounter.owner, UsageCounter.day, UsageCounter.action],
            set_={"count": UsageCounter.count + 1}, where=UsageCounter.count < limit,
        ).returning(UsageCounter.count)
    )
    return taken.first() is not None


async def _refuse(db, message: str) -> None:
    await db.rollback()
    raise HTTPException(status_code=429, detail=message)


async def take_from_site(db, action: str) -> None:
    """Counts one towards the site's total; the caller commits."""
    if not await _add_one(db, SITE, action, SITE_LIMITS[action]):
        logger.warning("The site reached today's limit for %s", NAMES[action])
        await _refuse(db, SITE_MESSAGE)


async def take(db, user: User, action: str) -> None:
    """Counts one action for this user and the site; raises 429 when either
    has none left today (and then counts neither)."""
    if not await _add_one(db, user.id, action, USER_LIMITS[action]):
        await _refuse(db, user_message(action))
    await take_from_site(db, action)
    await db.commit()


async def check(db, user: User, action: str) -> None:
    """Raises 429 when the user or the site has none left, without counting one."""
    used = {row.owner: row.count for row in (await db.scalars(select(UsageCounter).where(
        UsageCounter.owner.in_([user.id, SITE]), UsageCounter.day == today(), UsageCounter.action == action))).all()}
    if not user.is_guest and used.get(user.id, 0) >= USER_LIMITS[action]:
        raise HTTPException(status_code=429, detail=user_message(action))
    if used.get(SITE, 0) >= SITE_LIMITS[action]:
        raise HTTPException(status_code=429, detail=SITE_MESSAGE)


async def delete_old(session_factory) -> None:
    async with session_factory() as db:
        await db.execute(delete(UsageCounter).where(UsageCounter.day < today() - timedelta(days=KEEP_DAYS)))
        await db.commit()
