"""
Background runner for LangGraph search sessions.

A search (or a refinement after human review) runs as an asyncio task that
is independent of any HTTP request. Clients subscribe to its progress over
SSE and can disconnect and re-attach without stopping the run. A semaphore
caps how many graphs run at once, so a small instance is never asked to
analyze and embed jobs for many searches simultaneously.

Runs are kept in memory, so this assumes a single API process (one Uvicorn
worker). The durable state lives in the LangGraph Postgres checkpointer:
after a run finishes, or after a restart, the session result is read
back from there. With a run store, each run's status is recorded too, so
runs a restart cut off are resumed from their last checkpoint when the
server comes back (see run_store.py).
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from langgraph.types import Command

from app.agents.state import entries
from app.core.must_haves import lacks_must_have

logger = logging.getLogger(__name__)

FINISHED_RUN_TTL_SECONDS = 15 * 60

# Graph updates arrive when a node FINISHES. Each message says what that
# step did (from the search log) and what starts next, which is what the
# user is actually waiting on.
NEXT_STEP_LABELS = {
    "planner": "Searching job boards...",
    "broaden": "Searching job boards again...",
    "job_search": "Analyzing job requirements...",
    "jd_analysis": "Ranking matches against your profile...",
    "matching_ranking": "Checking how strong the matches are...",
    "hitl": "Updating your results...",
    "__interrupt__": "Ready for your review.",
}
FIRST_STEP_LABEL = "Planning the search from your request and resume..."
RESUME_STEP_LABEL = "Applying your feedback..."
CONTINUE_STEP_LABEL = "Continuing your search from where it stopped..."
RESTART_MESSAGE = "The server is restarting. Your search will continue from where it stopped."


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


SOURCE_NAMES = {"adzuna": "Adzuna", "remoteok": "RemoteOK", "company": "company careers pages"}


def _next_move(reflection: dict) -> str:
    counts = reflection.get("counts") or {}
    problem = reflection.get("problem")
    if problem == "too_senior":
        return (f"{counts['too_senior']} others ask for more experience than you have, "
                f"so I'm skipping {_join(reflection['skip_titles'])} titles...")
    if problem == "other_language":
        return (f"{counts['other_language']} others use a language you don't list, "
                f"so I'm adding {reflection['add_title']}...")
    if problem == "board_failed":
        return "A job board didn't answer, so I'm asking it again..."
    return "Broadening the search..."


def describe_step(node: str, update: dict | None) -> str:
    """Progress message for a finished node, using what it logged."""
    log = entries((update or {}).get("search_log"))  # nodes return only their own entries
    last = log[-1] if log else {}

    if node in ("planner", "broaden") and last.get("step") == "plan":
        if last.get("mode") == "retry":
            return "Searching job boards again..."
        probes = len(last.get("probes") or [])
        tested = f" after testing {probes} search{'es' if probes != 1 else ''}" if probes else ""
        verb = "Broadened the search" if node == "broaden" else "Planned the search"
        kept = last.get("kept") or 0
        kept = f" Kept {kept} job{'s' if kept != 1 else ''} from your results that still fit." if kept else ""
        return f"{verb}{tested}: {_join(last['terms'])} in {_join(last['locations'])}.{kept} Searching job boards..."
    if node == "job_search" and last.get("step") == "search":
        dropped = last.get("off_target", 0) + last.get("excluded", 0)
        note = f", skipped {dropped} off-target" if dropped else ""
        if last.get("too_old"):
            note += f", dropped {last['too_old']} posted over {last.get('max_age_days', 60)} days ago"
        sources = ", ".join(f"{count} from {SOURCE_NAMES.get(source, source)}"
                            for source, count in (last.get("new_by_source") or {}).items())
        sources = f" ({sources})" if sources else ""
        return f"Found {last.get('new', 0)} new listings{sources}{note}. Analyzing job requirements..."
    if node == "jd_analysis" and last.get("step") == "read":
        return (f"Read the {last['read']} of {last['found']} jobs that looked closest to your resume. "
                "Ranking matches against your profile...")
    if node == "reflect" and last.get("step") == "reflect":
        strong = last.get("strong_matches", 0)
        if last.get("decision") == "broaden":
            return f"Only {strong} good match{'es' if strong != 1 else ''} so far. {_next_move(last)}"
        return f"{strong} good match{'es' if strong != 1 else ''} or better. Preparing your results..."
    return NEXT_STEP_LABELS.get(node, "Working...")


class RunInProgressError(Exception):
    """Raised when a session already has a run that hasn't finished."""


def graph_config(session_id: str) -> dict:
    return {"configurable": {"thread_id": session_id}}


async def build_session_result(graph, session_id: str) -> dict | None:
    """Reads a session's latest checkpoint and shapes it for the client.

    Returns None if the session has no checkpoint at all.
    """
    snapshot = await graph.aget_state(graph_config(session_id))
    if not snapshot or not snapshot.values:
        return None

    awaiting_review = any(task.interrupts for task in snapshot.tasks)
    if awaiting_review:
        status = "awaiting_review"
    elif snapshot.next:
        # Checkpoint stopped mid-graph without an interrupt: the process
        # running it died (e.g. a deploy restarted the API).
        status = "interrupted"
    else:
        status = "completed"

    values = snapshot.values
    preferences = values.get("preferences") or {}
    return {
        "session_id": session_id,
        "status": status,
        "ranked_jobs": values.get("ranked_jobs", []),
        "explanations": values.get("explanations", {}),
        # keys starting with "_" are graph internals (e.g. _expanded_roles)
        "preferences": {k: v for k, v in preferences.items() if not k.startswith("_")},
        "iteration": values.get("iteration", 0),
        "search_log": values.get("search_log", []),
    }


def summarize(result: dict | None) -> dict | None:
    """What the list of past searches shows about one."""
    if not result:
        return None
    preferences, jobs = result.get("preferences") or {}, result.get("ranked_jobs") or []
    return {
        "role": preferences.get("role"),
        "locations": preferences.get("locations") or [],
        "good": sum(1 for job in jobs if job.get("match_tier") in ("strong", "good") and not lacks_must_have(job)),
        "total": len(jobs),
    }


@dataclass
class SearchRun:
    session_id: str
    events: list[dict] = field(default_factory=list)
    done: bool = False
    finished_at: float | None = None
    task: asyncio.Task | None = None
    _signal: asyncio.Event = field(default_factory=asyncio.Event)

    def publish(self, event: dict) -> None:
        self.events.append(event)
        # Wake every subscriber, then arm a fresh event for the next publish.
        self._signal.set()
        self._signal = asyncio.Event()

    def finish(self) -> None:
        self.done = True
        self.finished_at = time.monotonic()
        self._signal.set()


class SearchRunner:
    def __init__(self, graph, max_concurrent_runs: int = 2, store=None):
        self._graph = graph
        self._store = store  # RunStore, or None to not record run status
        self._runs: dict[str, SearchRun] = {}
        self._slots = asyncio.Semaphore(max_concurrent_runs)

    @property
    def graph(self):
        return self._graph

    def is_running(self, session_id: str) -> bool:
        run = self._runs.get(session_id)
        return run is not None and not run.done

    def start(self, session_id: str, graph_input: Any, resumed: bool = False) -> SearchRun:
        """Starts the graph for a session in the background.

        `graph_input` is the initial state for a new search, a
        `Command(resume=...)` to continue a session paused for review, or
        None to continue from the last checkpoint a restart cut off
        (`resumed`).
        """
        if self.is_running(session_id):
            raise RunInProgressError(session_id)

        self._prune_finished()
        run = SearchRun(session_id=session_id)
        self._runs[session_id] = run
        run.task = asyncio.create_task(self._execute(run, graph_input, resumed), name=f"search:{session_id}")
        return run

    async def _record(self, session_id: str, status: str, resumed: bool = False,
                      summary: dict | None = None) -> None:
        if self._store is not None:
            await self._store.record(session_id, status, resumed=resumed, summary=summary)

    async def _execute(self, run: SearchRun, graph_input: Any, resumed: bool = False) -> None:
        config = graph_config(run.session_id)
        try:
            # A new search is listed by what was asked for until it has results
            asked = graph_input.get("preferences") if isinstance(graph_input, dict) else None
            await self._record(run.session_id, "running", resumed=resumed, summary={
                "role": asked.get("role"), "locations": asked.get("locations") or []} if asked else None)
            if self._slots.locked():
                run.publish({"type": "progress", "node": "queued", "message": "Waiting for a free search slot..."})

            async with self._slots:
                first_label = (CONTINUE_STEP_LABEL if graph_input is None
                               else RESUME_STEP_LABEL if isinstance(graph_input, Command) else FIRST_STEP_LABEL)
                run.publish({"type": "progress", "node": "start", "message": first_label})
                async for chunk in self._graph.astream(graph_input, config=config, stream_mode="updates"):
                    for node_name, update in chunk.items():
                        message = describe_step(node_name, update if isinstance(update, dict) else None)
                        run.publish({"type": "progress", "node": node_name, "message": message})

                result = await build_session_result(self._graph, run.session_id)
            await self._record(run.session_id, (result or {}).get("status") or "failed",
                               summary=summarize(result))
            run.publish({"type": "complete", "result": result})

        except asyncio.CancelledError:
            # Left recorded as running: the next start resumes it. `retry`
            # tells the client to reconnect and wait for that.
            run.publish({"type": "error", "message": RESTART_MESSAGE, "retry": True})
            raise
        except Exception:
            logger.exception("Search run %s failed", run.session_id)
            await self._record(run.session_id, "failed")
            run.publish({"type": "error", "message": "The search failed. Please try again in a moment."})
        finally:
            run.finish()

    async def subscribe(self, session_id: str, heartbeat_seconds: float = 15) -> AsyncIterator[dict | None]:
        """Yields a run's events from the beginning, then live ones.

        Yields None when nothing happened for `heartbeat_seconds`, so the
        caller can send a keep-alive and proxies don't time out the stream.
        If there is no in-memory run (it finished long ago, or the server
        restarted), yields the result stored in the checkpoint instead.
        """
        run = self._runs.get(session_id)
        if run is None:
            result = await build_session_result(self._graph, session_id)
            if result is None:
                yield {"type": "error", "message": "Search session not found."}
            elif result["status"] == "interrupted":
                yield {"type": "error", "message": "This search was interrupted. Please start a new search."}
            else:
                yield {"type": "complete", "result": result}
            return

        index = 0
        while True:
            while index < len(run.events):
                yield run.events[index]
                index += 1
            if run.done:
                return
            # No await between the checks above and taking the signal, so
            # an event can't be published in between and missed.
            signal = run._signal
            try:
                await asyncio.wait_for(signal.wait(), timeout=heartbeat_seconds)
            except asyncio.TimeoutError:
                yield None

    def _prune_finished(self) -> None:
        now = time.monotonic()
        expired = [
            sid for sid, run in self._runs.items()
            if run.done and run.finished_at is not None and now - run.finished_at > FINISHED_RUN_TTL_SECONDS
        ]
        for sid in expired:
            del self._runs[sid]

    async def stop_user(self, user_id: str) -> int:
        """Stops a user's searches and forgets their results (their account is
        being deleted). Returns how many were running."""
        return await self._stop([sid for sid in self._runs if sid.startswith(f"{user_id}:")])

    async def stop(self, session_id: str) -> int:
        """Stops one search and forgets its result (it is being deleted)."""
        return await self._stop([session_id] if session_id in self._runs else [])

    async def _stop(self, session_ids: list[str]) -> int:
        runs = [self._runs.pop(sid) for sid in session_ids]
        tasks = [run.task for run in runs if run.task and not run.done]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        return len(tasks)

    async def shutdown(self) -> None:
        tasks = [run.task for run in self._runs.values() if run.task and not run.done]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
