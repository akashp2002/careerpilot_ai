"""
Explanations on demand: generated the first time a job card is opened,
streamed to the browser, and cached by job + resume version.

- Cached in Redis for a week (in memory when Redis isn't configured). The key
  covers the job's requirements, the exact resume the job was ranked against
  and the prompt version, so a new resume or a changed prompt gets a fresh
  explanation and nothing else does.
- One generation per key at a time: a second viewer (or a reopened card)
  joins the run in progress instead of paying for another model call.
- A run finishes and is cached even if the browser goes away mid-stream.
- At most MAX_CONCURRENT_RUNS model calls at once, to stay inside the model's
  per-minute limits; others wait their turn. Writing and checking each have a
  time limit (app/core/explainer.py, evidence.py), so a model that never
  answers can't hold a card, or a place in the queue, for good.
"""

import asyncio
import hashlib
import json
import logging
from collections import OrderedDict

from app.core import job_cache
from app.core.explainer import PROMPT_VERSION, explain_stream, job_requirements

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 7 * 24 * 3600
MAX_CONCURRENT_RUNS = 2
MEMORY_CACHE_SIZE = 300

_memory_cache: "OrderedDict[str, dict]" = OrderedDict()


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:20]


def profile_version(profile: dict) -> str:
    """Changes whenever the resume does."""
    return _digest({k: profile.get(k) for k in ("skills", "experience", "projects", "education")})


def cache_key(job: dict, profile: dict) -> str:
    job_part = _digest({
        "id": job.get("id"), "source": job.get("source"), "title": job.get("title"),
        "requirements": job_requirements(job),
        # The verdict follows the tier, and gaps follow the ranker's matches
        "tier": job.get("match_tier"),
        "matched": (job.get("score_breakdown") or {}).get("matched_skills"),
    })
    return f"explanation:{PROMPT_VERSION}:{job_part}:{profile_version(profile)}"


async def get_cached(key: str) -> dict | None:
    if key in _memory_cache:
        _memory_cache.move_to_end(key)
        return _memory_cache[key]
    if job_cache.redis_client is None:
        return None
    try:
        value = await asyncio.wait_for(job_cache.redis_client.get(key), job_cache.CACHE_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Explanation cache read failed: %s", e)
        return None
    if not value:
        return None
    try:
        return json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return None


async def store(key: str, value: dict) -> None:
    _memory_cache[key] = value
    _memory_cache.move_to_end(key)
    while len(_memory_cache) > MEMORY_CACHE_SIZE:
        _memory_cache.popitem(last=False)
    if job_cache.redis_client is None:
        return
    try:
        await asyncio.wait_for(job_cache.redis_client.set(key, json.dumps(value), ex=CACHE_TTL_SECONDS),
                               job_cache.CACHE_TIMEOUT_SECONDS)
    except Exception as e:
        logger.warning("Explanation cache write failed: %s", e)


def replay(cached: dict):
    """The events of a cached explanation, in the order they were streamed."""
    explanation = cached["explanation"]
    events = [{"type": "strength", **s} for s in explanation["strengths"]]
    events += [{"type": "weak", **w} for w in explanation["weak"]]
    events += [{"type": "gap", **g} for g in explanation["gaps"]]
    events.append({"type": "verdict", "text": explanation["verdict"]})
    events.append({"type": "complete", **cached, "cached": True})
    return events


class _Run:
    def __init__(self):
        self.events: list[dict] = []
        self.done = False
        self.changed = asyncio.Condition()

    async def add(self, event: dict, done: bool = False):
        async with self.changed:
            self.events.append(event)
            self.done = self.done or done
            self.changed.notify_all()


class ExplanationRuns:
    def __init__(self, max_concurrent: int = MAX_CONCURRENT_RUNS):
        self._runs: dict[str, _Run] = {}
        self._tasks: set[asyncio.Task] = set()
        self._slots = asyncio.Semaphore(max_concurrent)

    async def _generate(self, key: str, run: _Run, job: dict, profile: dict):
        try:
            if self._slots.locked():
                await run.add({"type": "status", "message": "Waiting for a free slot..."})
            async with self._slots:
                await run.add({"type": "status", "message": "Checking your resume against this job..."})
                async for event in explain_stream(job, profile):
                    if event["type"] == "complete":
                        result = {"explanation": event["explanation"], "dropped": event["dropped"]}
                        if event["checked"]:  # otherwise opening it again gives the check another go
                            await store(key, result)
                        await run.add({**event, "cached": False}, done=True)
                    else:
                        await run.add(event)
            if not run.done:
                await run.add({"type": "error", "message": "The explanation stopped early. Try again."}, done=True)
        except TimeoutError:
            logger.warning("Explanation took too long")
            await run.add({"type": "error", "message": "This is taking too long. Try again."}, done=True)
        except Exception:
            logger.exception("Explanation failed")
            await run.add({"type": "error", "message": "Couldn't write an explanation right now. Try again."},
                          done=True)
        finally:
            self._runs.pop(key, None)

    async def stream(self, job: dict, profile: dict):
        """Events for one job card: cached, joined, or newly generated."""
        key = cache_key(job, profile)
        cached = await get_cached(key)
        if cached:
            for event in replay(cached):
                yield event
            return

        run = self._runs.get(key)
        if run is None:
            run = self._runs[key] = _Run()
            # Not tied to this request: it finishes (and is cached) if the browser leaves
            task = asyncio.create_task(self._generate(key, run, job, profile))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        sent = 0
        while True:
            async with run.changed:
                await run.changed.wait_for(lambda: len(run.events) > sent or run.done)
                new, finished = run.events[sent:], run.done
            for event in new:
                yield event
            sent += len(new)
            if finished:
                return

    async def shutdown(self):
        for task in list(self._tasks):
            task.cancel()
