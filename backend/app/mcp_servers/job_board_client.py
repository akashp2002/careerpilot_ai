"""
MCP client for the job-board tools.

Connects to the FastMCP server in-process (memory transport): calls still go
through the MCP protocol and tool schemas, but no subprocess is started.
Previously every call spawned `python -m app.mcp_servers.job_board_server`,
which on a 1 GB instance meant ~10 cold Python processes per search.
"""

from fastmcp import Client

from app.mcp_servers.job_board_server import mcp


async def _call_tool(tool_name: str, arguments: dict) -> list[dict]:
    async with Client(mcp) as client:
        result = await client.call_tool(tool_name, arguments, raise_on_error=False)
    if result.is_error:
        raise RuntimeError(f"MCP tool '{tool_name}' failed: {result.content}")
    return result.data or []


async def search_adzuna_via_mcp(role: str, location: str, results_limit: int = 10) -> list[dict]:
    return await _call_tool(
        "search_jobs",
        {"role": role, "location": location, "results_limit": results_limit},
    )


async def search_remoteok_via_mcp(role: str, results_limit: int = 10) -> list[dict]:
    return await _call_tool(
        "search_remoteok_jobs",
        {"role": role, "results_limit": results_limit},
    )


def _dedupe_listings(listings: list[dict]) -> list[dict]:
    """Dedupes cross-posted jobs by normalized title+company pair, then
    orders them deterministically so repeated searches with the same
    underlying jobs consistently select the same subset - maximizing JD
    Analysis cache hit rate across runs, since the external APIs don't
    guarantee stable ordering between calls.

    Sources are interleaved (one from each in turn) rather than sorted one
    after another: only the first listings get analyzed, and sorting by
    source meant "adzuna" always filled every slot before any "remoteok"
    job, so remote jobs never appeared once Adzuna had enough results.
    """
    seen = set()
    by_source: dict[str, list[dict]] = {}
    for job in listings:
        key = ((job.get("title") or "").strip().lower(), (job.get("company") or "").strip().lower())
        if key not in seen:
            seen.add(key)
            by_source.setdefault(job.get("source") or "", []).append(job)

    queues = [sorted(jobs, key=lambda j: j.get("id") or "") for _, jobs in sorted(by_source.items())]
    interleaved = []
    for i in range(max((len(q) for q in queues), default=0)):
        interleaved.extend(q[i] for q in queues if i < len(q))
    return interleaved
