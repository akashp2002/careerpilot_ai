"""Past searches and saved jobs: what is listed, and whose it is."""

from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.api import library
from app.core import accounts
from app.core.rate_limit import limiter

USER = SimpleNamespace(id="u1")
JOB = {"id": "j1", "title": "Backend Engineer", "company": "Northwind", "redirect_url": "https://example.com/1",
       "match_tier": "good", "description": "long text", "ranking_signals": {"skills": 0.4}}


class _Db:
    """Answers scalar() calls in order, and remembers what was added and run."""

    def __init__(self, scalars=(), rows=()):
        self._scalars, self._rows = list(scalars), list(rows)
        self.added, self.statements, self.commits = [], [], 0

    async def scalar(self, _):
        return self._scalars.pop(0)

    async def scalars(self, _):
        return SimpleNamespace(all=lambda: self._rows)

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params))

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.commits += 1

    async def refresh(self, row):
        row.id = 7


class _Runner:
    def __init__(self, running=()):
        self.running, self.stopped = set(running), []

    def is_running(self, session_id):
        return session_id in self.running

    async def stop(self, session_id):
        self.stopped.append(session_id)


class _Graph:
    def __init__(self, jobs=(JOB,)):
        self.jobs = list(jobs)

    async def aget_state(self, _):
        return SimpleNamespace(values={"ranked_jobs": self.jobs, "preferences": {"role": "Python Developer",
                                       "locations": ["Pune"]}}, tasks=[], next=())


@pytest.fixture(autouse=True)
def _no_limits(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)


def _request(runner=None, graph=None):
    state = SimpleNamespace(runner=runner or _Runner(), graph=graph or _Graph())
    return Request({"type": "http", "headers": [], "app": SimpleNamespace(state=state), "path": "/", "method": "GET"})


def _run(session_id, status, summary):
    return SimpleNamespace(session_id=session_id, status=status, summary=summary, updated_at=datetime(2026, 12, 1))


async def test_only_a_search_the_server_is_running_is_shown_as_running():
    summary = {"role": "Data Analyst", "locations": ["Pune"]}
    db = _Db(rows=[_run("u1:a", "running", summary), _run("u1:b", "running", summary),
                   _run("u1:c", "interrupted", summary), _run("u1:d", "completed", {**summary, "good": 2, "total": 9})])
    listed = await library.list_searches(_request(_Runner(["u1:a"])), db=db, current_user=USER)
    assert [s["status"] for s in listed] == ["running", "failed", "failed", "completed"]
    assert (listed[3]["good"], listed[3]["total"], listed[0]["total"]) == (2, 9, None)
    assert db.commits == 0


async def test_a_search_from_before_summaries_gets_one_from_its_results():
    db = _Db(rows=[_run("u1:a", "awaiting_review", None)])
    listed = await library.list_searches(_request(), db=db, current_user=USER)
    assert {k: listed[0][k] for k in ("role", "locations", "good", "total")} == {
        "role": "Python Developer", "locations": ["Pune"], "good": 1, "total": 1}
    assert db.commits == 1


async def test_someone_elses_search_is_not_found():
    request, theirs = _request(), "u2:a"
    for call in (library.remove_search(request, theirs, db=None, current_user=USER),
                 library.search_ratings(request, theirs, db=None, current_user=USER),
                 library.save_job(request, library.SaveJob(session_id=theirs, job_id="j1"), db=None, current_user=USER)):
        with pytest.raises(HTTPException) as error:
            await call
        assert error.value.status_code == 404


async def test_deleting_a_search_stops_it_and_removes_its_state():
    db, runner = _Db(), _Runner()
    await accounts.delete_search(db, "u1:a", runner)
    assert runner.stopped == ["u1:a"] and db.commits == 1
    for table in accounts.CHECKPOINT_TABLES:
        assert any(s.startswith(f"DELETE FROM {table} ") and p == {"session": "u1:a"} for s, p in db.statements)


async def _save(db, job_id="j1"):
    payload = library.SaveJob(session_id="u1:a", job_id=job_id)
    return await library.save_job(_request(), payload, db=db, current_user=USER)


async def test_saving_keeps_the_jobs_details_from_the_search():
    db = _Db(scalars=[None, 0])
    saved = await _save(db)
    assert saved["job"]["title"] == "Backend Engineer" and saved["job"]["redirect_url"] == JOB["redirect_url"]
    assert "description" not in saved["job"] and "ranking_signals" not in saved["job"]
    assert saved["applied_at"] is None and len(db.added) == 1


async def test_saving_again_changes_nothing():
    row = SimpleNamespace(id=3, job=JOB, saved_at=datetime(2026, 12, 1), applied_at=datetime(2026, 12, 2))
    db = _Db(scalars=[row])
    assert (await _save(db))["id"] == 3
    assert db.added == [] and db.commits == 0


@pytest.mark.parametrize("count, job_id, status", [(library.MAX_SAVED_JOBS, "j1", 400), (0, "missing", 404)])
async def test_what_cant_be_saved(count, job_id, status):
    with pytest.raises(HTTPException) as error:
        await _save(_Db(scalars=[None, count]), job_id)
    assert error.value.status_code == status


async def test_marking_applied_twice_keeps_the_first_date():
    row = SimpleNamespace(id=3, job=JOB, saved_at=datetime(2026, 12, 1), applied_at=None)

    async def mark(applied):
        db = _Db(scalars=[row])
        return (await library.update_saved_job(_request(), 3, library.SavedJobUpdate(applied=applied), db=db,
                                               current_user=USER))["applied_at"]

    first = await mark(True)
    row.id = 3
    assert first and await mark(True) == first
    assert await mark(False) is None
