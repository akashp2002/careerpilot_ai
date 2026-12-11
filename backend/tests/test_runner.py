import asyncio
from types import SimpleNamespace

import pytest
from langgraph.types import Command

from app.agents.runner import RunInProgressError, SearchRunner


def _paused_snapshot():
    return SimpleNamespace(
        values={
            "ranked_jobs": [{"id": "1"}],
            "explanations": {"1": "Good fit"},
            "preferences": {"role": "AI Engineer", "_expanded_roles": ["AI Engineer"]},
            "iteration": 0,
        },
        tasks=[SimpleNamespace(interrupts=["review"])],
        next=("hitl",),
    )


class FakeGraph:
    """Stands in for the compiled LangGraph: streams node updates, then pauses."""

    def __init__(self, nodes=("planner", "job_search"), gate=None, fail=False, snapshot=None):
        self.nodes = nodes
        self.gate = gate
        self.fail = fail
        self.snapshot = snapshot if snapshot is not None else _paused_snapshot()
        self.active = 0
        self.max_active = 0

    async def astream(self, graph_input, config, stream_mode):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            for node in self.nodes:
                if self.gate:
                    await self.gate.wait()
                yield {node: {}} if isinstance(node, str) else node
            if self.fail:
                raise RuntimeError("LLM exploded")
            yield {"__interrupt__": ()}
        finally:
            self.active -= 1

    async def aget_state(self, config):
        return self.snapshot


async def _collect(runner, session_id, heartbeat=15):
    return [event async for event in runner.subscribe(session_id, heartbeat_seconds=heartbeat)]


async def test_late_subscriber_receives_full_history_and_result():
    runner = SearchRunner(FakeGraph())
    run = runner.start("u1:a", {})
    await run.task

    events = await _collect(runner, "u1:a")

    assert [e["message"] for e in events[:-1]] == [
        "Planning the search from your request and resume...",  # before the first node runs
        "Searching job boards...",                              # planner finished (no log: generic label)
        "Analyzing job requirements...",                        # job_search finished
        "Ready for your review.",
    ]
    result = events[-1]["result"]
    assert result["status"] == "awaiting_review"
    assert result["ranked_jobs"] == [{"id": "1"}]
    assert result["preferences"] == {"role": "AI Engineer"}  # internals stripped
    assert result["search_log"] == []


async def test_progress_messages_describe_what_each_step_did():
    plan = {"step": "plan", "round": 0, "terms": ["Backend Engineer", "Backend Developer"],
            "locations": ["Pune", "Remote"], "probes": [{}, {}]}
    search = {"step": "search", "new": 14, "off_target": 3, "excluded": 2,
              "new_by_source": {"company": 9, "adzuna": 5}}
    reflect = {"step": "reflect", "strong_matches": 2, "decision": "broaden"}
    broaden = {**plan, "round": 1, "probes": [], "terms": ["Backend Engineer", "Node.js Developer"]}
    done = {"step": "reflect", "strong_matches": 6, "decision": "enough"}
    nodes = [
        {"planner": {"search_log": [plan]}},
        {"job_search": {"search_log": [plan, search]}},
        {"reflect": {"search_log": [plan, search, reflect]}},
        {"broaden": {"search_log": [plan, search, reflect, broaden]}},
        {"reflect": {"search_log": [done]}},
    ]
    runner = SearchRunner(FakeGraph(nodes=nodes))
    run = runner.start("u1:a", {})
    await run.task

    messages = [e["message"] for e in run.events if e["type"] == "progress"]
    assert messages[1:6] == [
        "Planned the search after testing 2 searches: Backend Engineer and Backend Developer in Pune and Remote. Searching job boards...",
        "Found 14 new listings (9 from company careers pages, 5 from Adzuna), skipped 5 off-target. "
        "Analyzing job requirements...",
        "Only 2 good matches so far. Broadening the search...",
        "Broadened the search: Backend Engineer and Node.js Developer in Pune and Remote. Searching job boards...",
        "6 good matches or better. Writing explanations for the top ones...",
    ]


async def test_live_subscriber_gets_heartbeats_while_waiting():
    gate = asyncio.Event()
    runner = SearchRunner(FakeGraph(gate=gate))
    runner.start("u1:a", {})

    events = []
    async for event in runner.subscribe("u1:a", heartbeat_seconds=0.01):
        events.append(event)
        if event is None and not gate.is_set():
            gate.set()

    assert None in events
    assert events[-1]["type"] == "complete"


async def test_runs_beyond_the_limit_wait_their_turn():
    gate = asyncio.Event()
    graph = FakeGraph(gate=gate)
    runner = SearchRunner(graph, max_concurrent_runs=1)

    first = runner.start("u1:a", {})
    second = runner.start("u2:b", {})
    await asyncio.sleep(0.01)
    gate.set()
    await asyncio.gather(first.task, second.task)

    assert graph.max_active == 1
    assert second.events[0]["node"] == "queued"
    assert second.events[1]["node"] == "start"
    assert second.events[-1]["type"] == "complete"


async def test_resumed_run_starts_with_feedback_message():
    runner = SearchRunner(FakeGraph())
    run = runner.start("u1:a", Command(resume={"approved": True}))
    await run.task
    assert run.events[0]["message"] == "Applying your feedback..."


async def test_failed_run_publishes_an_error_event():
    runner = SearchRunner(FakeGraph(fail=True))
    run = runner.start("u1:a", {})
    await run.task

    assert run.events[-1] == {"type": "error", "message": "The search failed. Please try again in a moment."}
    assert not runner.is_running("u1:a")


async def test_cannot_start_a_session_that_is_still_running():
    gate = asyncio.Event()
    runner = SearchRunner(FakeGraph(gate=gate))
    run = runner.start("u1:a", {})

    with pytest.raises(RunInProgressError):
        runner.start("u1:a", {})

    gate.set()
    await run.task
    runner.start("u1:a", {})  # allowed once the previous run finished


async def test_subscribing_without_a_run_reads_the_checkpoint():
    runner = SearchRunner(FakeGraph())
    events = await _collect(runner, "u1:old")
    assert events[0]["type"] == "complete"
    assert events[0]["result"]["status"] == "awaiting_review"


async def test_checkpoint_left_mid_graph_is_reported_as_interrupted():
    snapshot = SimpleNamespace(values={"ranked_jobs": []}, tasks=[], next=("jd_analysis",))
    runner = SearchRunner(FakeGraph(snapshot=snapshot))

    events = await _collect(runner, "u1:old")

    assert events == [{"type": "error", "message": "This search was interrupted. Please start a new search."}]


async def test_unknown_session_reports_not_found():
    runner = SearchRunner(FakeGraph(snapshot=SimpleNamespace(values={}, tasks=[], next=())))
    events = await _collect(runner, "u1:nope")
    assert events == [{"type": "error", "message": "Search session not found."}]


async def test_shutdown_cancels_active_runs():
    runner = SearchRunner(FakeGraph(gate=asyncio.Event()))
    run = runner.start("u1:a", {})
    await asyncio.sleep(0)

    await runner.shutdown()

    assert run.done
    assert run.events[-1]["type"] == "error"
