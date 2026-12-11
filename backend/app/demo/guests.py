"""
Guest accounts, so people without an account (recruiters) can try the app.

"Try the demo" creates a private, temporary account per visitor with a
prepared sample profile (app/data/demo_profile.json, built from a synthetic
resume by app/demo/build_profile.py), so it costs no model call. Guests
use the real app: searches, refinements, ratings and explanations all run.

What a guest can spend is capped, per guest and across all guests per day,
since every search uses the shared Groq and Adzuna quotas:

    GUEST_SEARCH_LIMIT        searches, refinements and re-ranks per guest
    GUEST_EXPLANATION_LIMIT   match explanations per guest
    GUEST_UPLOAD_LIMIT        resume uploads per guest
    GUEST_DAILY_ACCOUNTS      guests created in 24 hours
    GUEST_DAILY_SEARCHES      searches by all guests created in 24 hours

Counters are increased with one conditional UPDATE, so two requests at once
can't both take the last one. A guest and everything they made (profile,
ratings, run records, search checkpoints) is deleted GUEST_LIFETIME after it
was created; their login stops working at the same time.
"""

import asyncio
import json
import logging
import os
import secrets
import uuid
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from fastapi import HTTPException, Request
from sqlalchemy import func, select, update

from app.core.security import create_access_token, get_password_hash
from app.models.db_models import CandidateProfile, SearchRun, User

logger = logging.getLogger(__name__)

GUEST_LIFETIME = timedelta(hours=24)
GUEST_EMAIL_DOMAIN = "guest.careerpilot.invalid"  # .invalid: can never be a real address
CLEANUP_INTERVAL_SECONDS = 60 * 60
DEMO_PROFILE = Path(__file__).parent.parent / "data" / "demo_profile.json"


def _limit(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


LIMITS = {
    "search": _limit("GUEST_SEARCH_LIMIT", 5),
    "explanation": _limit("GUEST_EXPLANATION_LIMIT", 20),
    "upload": _limit("GUEST_UPLOAD_LIMIT", 2),
}
DAILY_ACCOUNTS = _limit("GUEST_DAILY_ACCOUNTS", 100)
DAILY_SEARCHES = _limit("GUEST_DAILY_SEARCHES", 60)

COLUMNS = {"search": User.guest_searches, "explanation": User.guest_explanations, "upload": User.guest_uploads}
LIMIT_MESSAGES = {
    "search": "The demo includes {n} searches and refinements. Create a free account to keep going.",
    "explanation": "The demo includes {n} match explanations. Create a free account to keep going.",
    "upload": "The demo allows {n} resume uploads. Create a free account to use your own resume.",
}
BUSY_MESSAGE = "The demo has had a lot of visitors today. Create a free account, or try again tomorrow."


@lru_cache(maxsize=1)
def demo_profile() -> dict:
    return json.loads(DEMO_PROFILE.read_text(encoding="utf-8"))


def client_ip(request: Request) -> str:
    """The visitor's address, from the proxy's headers when it sets them."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return request.headers.get("x-real-ip") or forwarded or (request.client.host if request.client else "unknown")


def guest_key(request: Request) -> str:
    return f"guest-ip:{client_ip(request)}"


async def create_guest(db) -> tuple[User, str]:
    """A new guest with the sample profile, and a login token that expires
    when the guest is deleted."""
    since = datetime.utcnow() - GUEST_LIFETIME
    recent = await db.scalar(select(func.count()).select_from(User)
                             .where(User.is_guest.is_(True), User.created_at >= since))
    if recent >= DAILY_ACCOUNTS:
        raise HTTPException(status_code=429, detail=BUSY_MESSAGE)

    user = User(id=str(uuid.uuid4()), email=f"guest-{uuid.uuid4().hex[:12]}@{GUEST_EMAIL_DOMAIN}",
                hashed_password=get_password_hash(secrets.token_urlsafe(32)),  # nobody can sign in with it
                is_guest=True, created_at=datetime.utcnow())
    db.add(user)
    await db.flush()
    db.add(CandidateProfile(user_id=user.id, **demo_profile()))
    await db.commit()
    token = create_access_token(data={"sub": user.id, "guest": True}, expires_delta=GUEST_LIFETIME)
    return user, token


def guest_status(user: User) -> dict | None:
    if not user.is_guest:
        return None
    used = {"search": user.guest_searches or 0, "explanation": user.guest_explanations or 0,
            "upload": user.guest_uploads or 0}
    return {
        "expires_at": (user.created_at + GUEST_LIFETIME).isoformat() + "Z",
        "searches_left": max(0, LIMITS["search"] - used["search"]),
        "explanations_left": max(0, LIMITS["explanation"] - used["explanation"]),
        "limits": LIMITS,
    }


async def charge(db, user: User, action: str) -> None:
    """Counts one action against a guest's allowance; raises 429 when it's
    used up. Does nothing for registered users."""
    if not user.is_guest:
        return
    column, limit = COLUMNS[action], LIMITS[action]
    if action == "search":
        since = datetime.utcnow() - GUEST_LIFETIME
        today = await db.scalar(select(func.coalesce(func.sum(User.guest_searches), 0))
                                .where(User.is_guest.is_(True), User.created_at >= since))
        if today >= DAILY_SEARCHES:
            raise HTTPException(status_code=429, detail=BUSY_MESSAGE)
    taken = await db.execute(
        update(User).where(User.id == user.id, func.coalesce(column, 0) < limit)
        .values({column: func.coalesce(column, 0) + 1}).returning(User.id)
    )
    if taken.first() is None:
        await db.rollback()
        raise HTTPException(status_code=429, detail=LIMIT_MESSAGES[action].format(n=limit))
    await db.commit()


async def delete_expired_guests(session_factory, checkpointer=None) -> int:
    """Deletes guests past their lifetime with everything they made."""
    from sqlalchemy import delete

    cutoff = datetime.utcnow() - GUEST_LIFETIME - timedelta(minutes=5)
    async with session_factory() as db:
        ids = (await db.scalars(select(User.id).where(User.is_guest.is_(True), User.created_at < cutoff)
                                .limit(500))).all()
        if not ids:
            return 0
        runs = (await db.execute(select(SearchRun.session_id, SearchRun.user_id)
                                 .where(SearchRun.user_id.in_(ids)))).all()
        sessions = [session_id for session_id, _ in runs]
        if checkpointer is not None:
            kept = set()
            for session_id, user_id in runs:
                try:
                    await checkpointer.adelete_thread(session_id)
                except Exception as e:
                    # Keep the guest (and the record of their searches) for
                    # the next pass, rather than leave checkpoints behind
                    logger.warning("Couldn't delete checkpoints of a guest search: %r", e)
                    kept.add(user_id)
            ids = [i for i in ids if i not in kept]
            if not ids:
                return 0
        await db.execute(delete(CandidateProfile).where(CandidateProfile.user_id.in_(ids)))
        await db.execute(delete(User).where(User.id.in_(ids)))  # ratings and run records cascade
        await db.commit()
    logger.info("Deleted %d expired guest accounts (%d searches)", len(ids), len(sessions))
    return len(ids)


async def guest_cleanup_loop(session_factory, checkpointer) -> None:
    while True:
        try:
            await delete_expired_guests(session_factory, checkpointer)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Guest cleanup failed")
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
