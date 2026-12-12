"""
Run status, kept in Postgres so runs a restart cut off are picked up again.

The graph's own state is already durable (the LangGraph checkpointer saves
it after every node). What a restart loses is the asyncio task driving the
graph. So the runner records each run's status here, and on startup
`resume_interrupted` restarts the runs still marked running from their last
checkpoint (`graph.astream(None, ...)`): a deploy in the middle of a search
costs the node that was running, not the search.

A run is resumed at most MAX_RESUMES times, and only if it was active in the
last MAX_AGE: a run that keeps taking the server down, or that nobody is
waiting for any more, is marked failed instead.
"""

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update

from app.ranking.votes import user_of_session

logger = logging.getLogger(__name__)

RUNNING = "running"
FAILED = "failed"
MAX_RESUMES = 2
MAX_AGE = timedelta(hours=6)
DB_TIMEOUT_SECONDS = 5


class RunStore:
    async def record(self, session_id: str, status: str, resumed: bool = False,
                     summary: dict | None = None) -> None:
        """Saves a run's status, and its summary when given. A failure is
        logged, never raised: the search itself doesn't depend on it."""
        try:
            await asyncio.wait_for(self._record(session_id, status, resumed, summary), DB_TIMEOUT_SECONDS)
        except Exception as e:
            logger.warning("Couldn't record run status for %s: %r", session_id, e)

    async def _record(self, session_id: str, status: str, resumed: bool, summary: dict | None) -> None:
        from app.core.database import AsyncSessionLocal
        from app.models.db_models import SearchRun

        user_id = user_of_session(session_id)
        if not user_id:
            return
        now = datetime.utcnow()
        async with AsyncSessionLocal() as session:
            row = await session.get(SearchRun, session_id)
            if row is None:
                session.add(SearchRun(session_id=session_id, user_id=user_id, status=status, resume_count=0,
                                      summary=summary, started_at=now, updated_at=now))
            else:
                row.status = status
                row.updated_at = now
                if summary is not None:
                    row.summary = summary
                if resumed:
                    row.resume_count += 1
                elif status == RUNNING:
                    row.resume_count = 0  # a new run of the session (a refinement): a fresh allowance
            await session.commit()

    async def to_resume(self) -> list[str]:
        """Runs a restart cut off that should be picked up again. Ones too old,
        or resumed too often, are marked failed."""
        from app.core.database import AsyncSessionLocal
        from app.models.db_models import SearchRun

        cutoff = datetime.utcnow() - MAX_AGE
        try:
            async with AsyncSessionLocal() as session:
                rows = (await session.scalars(select(SearchRun).where(SearchRun.status == RUNNING))).all()
                keep = [r.session_id for r in rows if r.updated_at >= cutoff and r.resume_count < MAX_RESUMES]
                give_up = [r.session_id for r in rows if r.session_id not in keep]
                if give_up:
                    await session.execute(update(SearchRun).where(SearchRun.session_id.in_(give_up))
                                          .values(status=FAILED, updated_at=datetime.utcnow()))
                    await session.commit()
                    logger.info("Not resuming %d old or repeatedly interrupted runs", len(give_up))
            return keep
        except Exception as e:
            logger.warning("Couldn't read interrupted runs: %r", e)
            return []


async def resume_interrupted(runner, store) -> list[str]:
    """Restarts, from their last checkpoint, the runs a restart cut off.
    Returns the session ids resumed."""
    from app.agents.runner import build_session_result

    resumed = []
    for session_id in await store.to_resume():
        try:
            result = await build_session_result(runner.graph, session_id)
        except Exception as e:
            logger.warning("Couldn't read the checkpoint of %s: %r", session_id, e)
            continue
        if result and result["status"] == "interrupted":
            runner.start(session_id, None, resumed=True)
            resumed.append(session_id)
        else:
            # It finished (or never saved a checkpoint) before the restart
            await store.record(session_id, result["status"] if result else FAILED)
    if resumed:
        logger.info("Resumed %d interrupted search runs", len(resumed))
    return resumed
