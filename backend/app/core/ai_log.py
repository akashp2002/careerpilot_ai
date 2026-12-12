"""
A record of every AI call: which step made it, the model, how long it took,
the tokens it used and how it ended. See app/ai_report.py for the summary.

Nothing anyone wrote is kept: no prompt, reply, resume text, user id or error
message (Groq's can quote the model's answer), only the error's type.

Recording never slows or breaks a call: records wait in memory and a
background loop saves them every few seconds. If the database is away they
wait for the next round, and past MAX_WAITING the oldest are dropped.
"""

import asyncio
import logging
import time
from collections import deque
from datetime import datetime, timedelta

from groq import BadRequestError, RateLimitError
from sqlalchemy import delete, insert

from app.models.db_models import AICall

logger = logging.getLogger(__name__)

SAVE_EVERY_SECONDS = 10
SAVE_TIMEOUT_SECONDS = 5
MAX_WAITING = 2000
KEEP_DAYS = 30

# How a call can end
OK = "ok"
RATE_LIMITED = "rate_limited"  # asked to slow down
DAILY_QUOTA = "daily_quota"    # nothing left for today
BAD_ANSWER = "bad_answer"      # an answer came, but not one the app could use
TIMEOUT = "timeout"
CANCELLED = "cancelled"        # the app stopped waiting for it
ERROR = "error"

# Not a provider: the app went on without an AI answer
RULES = "rules"

_waiting: deque[dict] = deque(maxlen=MAX_WAITING)


def is_daily_quota_error(error: BaseException) -> bool:
    message = str(error)
    return "tokens per day" in message or "TPD" in message or "requests per day" in message or "RPD" in message


def outcome_of(error: BaseException) -> str:
    if isinstance(error, (asyncio.CancelledError, GeneratorExit)):
        return CANCELLED
    if isinstance(error, RateLimitError):
        return DAILY_QUOTA if is_daily_quota_error(error) else RATE_LIMITED
    if getattr(error, "code", None) == 429:  # Gemini's errors carry the status as `code`
        return RATE_LIMITED
    if isinstance(error, BadRequestError) and any(
            code in str(error) for code in ("json_validate_failed", "tool_use_failed")):
        return BAD_ANSWER
    if isinstance(error, TimeoutError) or "Timeout" in type(error).__name__:
        return TIMEOUT
    return ERROR


def _add(step: str, provider: str, model: str | None, outcome: str, duration_ms: int = 0,
         input_tokens: int = 0, output_tokens: int = 0, error: str | None = None) -> None:
    _waiting.append({
        "created_at": datetime.utcnow(), "step": step[:30], "provider": provider, "model": model and model[:80],
        "outcome": outcome, "duration_ms": duration_ms, "input_tokens": input_tokens,
        "output_tokens": output_tokens, "error": error and error[:60],
    })


class call:
    """Records the AI call made inside it, however it ends:

        with ai_log.call("plan", "groq", model) as record:
            response = await ...
            record.groq_usage(response)
    """

    def __init__(self, step: str, provider: str, model: str):
        self.step, self.provider, self.model = step, provider, model
        self.input_tokens = self.output_tokens = 0

    def __enter__(self):
        self._started = time.monotonic()
        return self

    def __exit__(self, kind, error, traceback) -> bool:
        _add(self.step, self.provider, self.model,
             outcome_of(error) if error is not None else OK,
             round((time.monotonic() - self._started) * 1000),
             self.input_tokens, self.output_tokens, type(error).__name__ if error is not None else None)
        return False

    def groq_usage(self, reply) -> None:
        """Takes the tokens from a reply, or from a stream's last chunk."""
        usage = getattr(reply, "usage", None) or getattr(getattr(reply, "x_groq", None), "usage", None)
        if usage is not None:
            self.input_tokens = getattr(usage, "prompt_tokens", None) or 0
            self.output_tokens = getattr(usage, "completion_tokens", None) or 0

    def gemini_usage(self, reply) -> None:
        usage = getattr(reply, "usage_metadata", None)
        if usage is not None:
            self.input_tokens = getattr(usage, "prompt_token_count", None) or 0
            self.output_tokens = ((getattr(usage, "candidates_token_count", None) or 0)
                                  + (getattr(usage, "thoughts_token_count", None) or 0))


def bad_answer(step: str) -> None:
    """An answer arrived but the app couldn't use it."""
    _add(step, "app", None, BAD_ANSWER)


def used_rules(step: str) -> None:
    """No usable answer at all, so the app's own rules did the step."""
    _add(step, "app", None, RULES)


async def save(session_factory) -> int:
    """Writes the waiting records; on failure they wait for the next time."""
    if not _waiting:
        return 0
    batch = list(_waiting)
    _waiting.clear()
    try:
        async with asyncio.timeout(SAVE_TIMEOUT_SECONDS):
            async with session_factory() as db:
                await db.execute(insert(AICall), batch)
                await db.commit()
    except BaseException:
        # Older ones first again; extendleft would drop new ones when full
        merged = batch + list(_waiting)
        _waiting.clear()
        _waiting.extend(merged)
        raise
    return len(batch)


async def save_loop(session_factory) -> None:
    while True:
        await asyncio.sleep(SAVE_EVERY_SECONDS)
        try:
            await save(session_factory)
        except Exception as e:
            logger.warning("Couldn't save AI call records, will try again: %s", type(e).__name__)


async def delete_old(session_factory) -> None:
    async with session_factory() as db:
        await db.execute(delete(AICall).where(AICall.created_at < datetime.utcnow() - timedelta(days=KEEP_DAYS)))
        await db.commit()
