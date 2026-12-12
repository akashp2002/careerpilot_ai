"""Deleting an account."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.agents.runner import SearchRunner
from app.api import auth
from app.core import accounts
from app.core.rate_limit import limiter


class _Db:
    def __init__(self):
        self.steps = []

    async def execute(self, statement, params=None):
        self.steps.append((str(statement), params))

    async def commit(self):
        self.steps.append(("commit", None))


class _Runner:
    def __init__(self, *stopped):
        self.stopped = list(stopped)

    async def stop_user(self, user_id):
        return self.stopped.pop(0)


async def test_everything_goes_in_one_transaction():
    db = _Db()
    await accounts.delete_account(db, SimpleNamespace(id="u1"), _Runner(1, 0))

    statements = [s for s, _ in db.steps]
    assert statements.count("commit") == 1 and statements[-1] == "commit"
    for table in ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "candidate_profiles", "usage_counters", "users"):
        assert any(s.startswith(f"DELETE FROM {table} ") for s in statements), table
    # "u1:" so that a user whose id only starts the same isn't touched
    assert [p["owner"] for _, p in db.steps if p] == ["u1:"] * 3


async def test_a_search_started_meanwhile_is_cleared_too():
    db = _Db()
    await accounts.delete_account(db, SimpleNamespace(id="u1"), _Runner(0, 1))
    assert [p["owner"] for _, p in db.steps if p] == ["u1:"] * 6
    assert db.steps[-1][0] == "commit"


async def test_stopping_a_users_searches_leaves_other_peoples():
    class Graph:
        async def astream(self, *_, **__):
            await asyncio.sleep(60)
            yield {}

    runner = SearchRunner(Graph(), max_concurrent_runs=5)
    for session in ("u1:a", "u1:b", "u2:c"):
        runner.start(session, {})
    await asyncio.sleep(0)

    assert await runner.stop_user("u1") == 2
    assert not runner.is_running("u1:a") and runner.is_running("u2:c")
    assert await runner.stop_user("u1") == 0
    await runner.shutdown()


async def _delete(monkeypatch, *, is_guest=False, password_ok=True):
    deleted = []

    async def delete_account(db, user, runner):
        deleted.append(user.id)

    monkeypatch.setattr(auth, "delete_account", delete_account)
    monkeypatch.setattr(auth, "verify_password", lambda *_: password_ok)
    monkeypatch.setattr(limiter, "enabled", False)
    app = SimpleNamespace(state=SimpleNamespace())
    request = Request({"type": "http", "headers": [], "app": app, "path": "/", "method": "POST"})
    user = SimpleNamespace(id="u1", is_guest=is_guest, hashed_password="hash")
    try:
        await auth.delete_my_account(request, auth.DeleteAccount(password="pw"), db=None, current_user=user)
    except HTTPException as e:
        return e.status_code, deleted
    return 204, deleted


async def test_deleting_needs_the_password(monkeypatch):
    assert await _delete(monkeypatch) == (204, ["u1"])
    # 403, not 401: the app signs people out on a 401
    assert await _delete(monkeypatch, password_ok=False) == (403, [])


async def test_a_demo_guest_has_no_account_to_delete(monkeypatch):
    assert await _delete(monkeypatch, is_guest=True) == (400, [])
