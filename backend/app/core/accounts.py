"""
Deleting an account and everything stored about it.

Besides the account row that is the resume profile, ratings, saved jobs, run
records and the searches themselves. A search's state (with a copy of the
resume it ranked against) lives in the LangGraph checkpointer's tables, keyed
by a thread id that starts with the user's id. Those tables are in the same
database, so it all goes in one transaction: a failure deletes nothing,
rather than leaving an account half gone.
"""

import logging

from sqlalchemy import delete, text

from app.models.db_models import CandidateProfile, SearchRun, UsageCounter, User

logger = logging.getLogger(__name__)

# Where the checkpointer keeps a thread (what its adelete_thread clears). Read
# by user rather than from search_runs, which older searches aren't listed in.
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


async def _delete_searches(db, user_id: str) -> None:
    for table in CHECKPOINT_TABLES:
        await db.execute(text(f"DELETE FROM {table} WHERE starts_with(thread_id, :owner)"), {"owner": f"{user_id}:"})


async def delete_search(db, session_id: str, runner=None) -> None:
    """Deletes one search: its state, its results and its place in the list."""
    if runner is not None:
        await runner.stop(session_id)
    for table in CHECKPOINT_TABLES:
        await db.execute(text(f"DELETE FROM {table} WHERE thread_id = :session"), {"session": session_id})
    await db.execute(delete(SearchRun).where(SearchRun.session_id == session_id))
    await db.commit()


async def delete_account(db, user: User, runner=None) -> None:
    """Deletes a user for good. A search still running is stopped first, so
    it can't save its state again afterwards."""
    user_id = user.id
    if runner is not None:
        await runner.stop_user(user_id)
    await _delete_searches(db, user_id)
    await db.execute(delete(CandidateProfile).where(CandidateProfile.user_id == user_id))
    await db.execute(delete(UsageCounter).where(UsageCounter.owner == user_id))
    await db.execute(delete(User).where(User.id == user_id))  # ratings, saved jobs and run records cascade
    await db.commit()
    # One started from another tab while this was deleting
    if runner is not None and await runner.stop_user(user_id):
        await _delete_searches(db, user_id)
        await db.commit()
    logger.info("Deleted an account at its owner's request")
