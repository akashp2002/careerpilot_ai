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

A guest who creates an account keeps what they did: the guest becomes the
account (keep_as_account). If they never uploaded their own resume, the
sample and what was done with it go, so the account starts clean.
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

from app.core import ai_log, usage
from app.core.rate_limit import client_ip
from app.core.security import create_access_token, get_password_hash
from app.models.db_models import CandidateProfile, MatchFeedback, SearchRun, User, UserPreference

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


def guest_key(request: Request) -> str:
    return f"guest-ip:{client_ip(request)}"


def signup_key(request: Request) -> str:
    """By address even with a token attached, so signing in doesn't reset it."""
    return f"signup-ip:{client_ip(request)}"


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


async def check_allowance(db, user: User, action: str) -> None:
    """Raises 429 when someone has none of this action left, without counting
    one. For a request that does slow work before it knows whether the action
    happens (a refinement the model may answer with a question): check
    first, then charge() once it does."""
    await usage.check(db, user, action)
    if not user.is_guest:
        return
    limit = LIMITS[action]
    if (getattr(user, COLUMNS[action].key) or 0) >= limit:
        raise HTTPException(status_code=429, detail=LIMIT_MESSAGES[action].format(n=limit))


async def charge(db, user: User, action: str) -> None:
    """Counts one action against a guest's allowance, or a registered user's
    for the day, and the site's; raises 429 when one is used up."""
    if not user.is_guest:
        await usage.take(db, user, action)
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
    await usage.take_from_site(db, action)
    await db.commit()


async def keep_as_account(db, user: User, email: str, password: str, checkpointer=None) -> bool:
    """Turns a guest into a registered account with this email and password.

    Their own resume, searches, ratings and preferences stay. With only the
    sample resume, the sample, what was rated and remembered with it and its
    searches are deleted, so the account starts like a new one. Returns whether the guest had their
    own resume. The caller checks the email is free.
    """
    from sqlalchemy import delete

    profile = await db.scalar(select(CandidateProfile).where(CandidateProfile.user_id == user.id))
    own_resume = profile is not None and profile.raw_text != demo_profile()["raw_text"]
    if not own_resume:
        sessions = (await db.scalars(select(SearchRun.session_id).where(SearchRun.user_id == user.id))).all()
        for session_id in sessions if checkpointer is not None else []:
            try:
                await checkpointer.adelete_thread(session_id)
            except Exception as e:
                logger.warning("Couldn't delete checkpoints of a sample search: %r", e)
        await db.execute(delete(SearchRun).where(SearchRun.user_id == user.id))
        await db.execute(delete(MatchFeedback).where(MatchFeedback.user_id == user.id))
        await db.execute(delete(UserPreference).where(UserPreference.user_id == user.id))
        if profile is not None:
            await db.delete(profile)

    user.email = email
    user.hashed_password = get_password_hash(password)
    user.is_guest = False
    user.guest_searches = user.guest_explanations = user.guest_uploads = 0
    await db.commit()
    return own_resume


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
            await usage.delete_old(session_factory)
            await ai_log.delete_old(session_factory)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Guest cleanup failed")
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
