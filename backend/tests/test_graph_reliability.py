"""Reducers, and per-node retries and timeouts."""

import asyncio
from typing import Annotated, TypedDict

import httpx
import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from app.agents import graph as search_graph
from app.agents.graph import is_transient, retry
from app.agents.state import append, entries, merge_unique, replace


def test_reducers_add_by_default_and_replace_on_request():
    assert append([1, 2], [3]) == [1, 2, 3]
    assert append([1, 2], replace([9])) == [9]
    assert append(None, None) == []
    assert merge_unique(["b", "a"], ["c", "a"]) == ["a", "b", "c"]
    assert merge_unique(["a"], replace([])) == []
    assert entries(replace([1])) == [1] and entries([2]) == [2] and entries(None) == []


def test_only_transient_failures_are_retried():
    from langgraph.errors import NodeTimeoutError

    assert is_transient(NodeTimeoutError("n", 1.0, kind="run", run_timeout=1.0))
    assert is_transient(httpx.ConnectError("refused"))
    request = httpx.Request("GET", "https://x")
    assert is_transient(httpx.HTTPStatusError("bad", request=request, response=httpx.Response(503, request=request)))
    assert not is_transient(httpx.HTTPStatusError("bad", request=request, response=httpx.Response(404, request=request)))
    assert not is_transient(ValueError("a bug"))
    assert not is_transient(KeyError("a bug"))


def test_every_working_node_has_a_policy():
    nodes = search_graph.builder.nodes
    for name, (attempts, seconds) in search_graph.NODE_POLICIES.items():
        spec = nodes[name]
        assert spec.retry_policy is not None and spec.retry_policy.max_attempts == attempts
        assert spec.timeout is not None and spec.timeout.run_timeout == seconds


class _State(TypedDict, total=False):
    log: Annotated[list, append]
    done: bool


async def test_a_hung_node_is_stopped_and_retried():
    calls = []

    async def flaky(state):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.sleep(5)  # hangs the first time
        return {"log": ["ran"], "done": True}

    builder = StateGraph(_State)
    builder.add_node("flaky", flaky, retry_policy=retry(2), timeout=0.2)
    builder.set_entry_point("flaky")
    builder.add_edge("flaky", END)
    graph = builder.compile(checkpointer=MemorySaver())

    result = await graph.ainvoke({"log": ["start"]}, {"configurable": {"thread_id": "t"}})
    assert len(calls) == 2
    assert result["log"] == ["start", "ran"]  # the node added its entry; nothing was copied


async def test_a_bug_is_not_retried():
    calls = []

    async def buggy(state):
        calls.append(1)
        raise ValueError("bug")

    builder = StateGraph(_State)
    builder.add_node("buggy", buggy, retry_policy=retry(3), timeout=5)
    builder.set_entry_point("buggy")
    builder.add_edge("buggy", END)
    graph = builder.compile(checkpointer=MemorySaver())

    with pytest.raises(ValueError):
        await graph.ainvoke({}, {"configurable": {"thread_id": "t"}})
    assert len(calls) == 1
