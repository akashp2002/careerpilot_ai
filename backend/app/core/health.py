"""
Whether the app can do its job, for uptime monitors and the deploy.

The address is public, so the answer says only "ok" or "unavailable" (the
reason is in the log), and a result is reused for a few seconds so that
calling it often doesn't load the database.
"""

import asyncio
import logging
import time

from sqlalchemy import text

from app.core.database import engine

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 3
REUSE_SECONDS = 5


class DatabaseCheck:
    def __init__(self, db_engine=engine):
        self._engine = db_engine
        self._lock = asyncio.Lock()
        self._ok = False
        self._checked_at: float | None = None

    async def _query(self) -> None:
        async with self._engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def ok(self) -> bool:
        async with self._lock:  # many callers at once share one query
            if self._checked_at is None or time.monotonic() - self._checked_at >= REUSE_SECONDS:
                try:
                    await asyncio.wait_for(self._query(), TIMEOUT_SECONDS)
                    self._ok = True
                except Exception as e:
                    logger.error("Health check: the database didn't answer: %s", type(e).__name__)
                    self._ok = False
                self._checked_at = time.monotonic()
            return self._ok


database = DatabaseCheck()
