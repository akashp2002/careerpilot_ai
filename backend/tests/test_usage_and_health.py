"""Daily limits, visitors' addresses and the health check. The counting
statement itself needs Postgres and is checked by hand."""

import asyncio
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import usage
from app.core.health import DatabaseCheck
from app.core.rate_limit import client_ip, login_key

USER = SimpleNamespace(id="u1", is_guest=False)
GUEST = SimpleNamespace(id="g1", is_guest=True)


class _Db:
    def __init__(self, counts=None):
        self.counts = counts or {}
        self.commits = self.rollbacks = 0

    async def scalars(self, _):
        return SimpleNamespace(all=lambda: [SimpleNamespace(owner=o, count=c) for o, c in self.counts.items()])

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1


@pytest.fixture
def counter(monkeypatch):
    """_add_one without Postgres: owners in `full` have none left."""
    state = SimpleNamespace(full=set(), taken=[])

    async def add_one(_, owner, action, limit):
        if owner in state.full:
            return False
        state.taken.append((owner, action, limit))
        return True

    monkeypatch.setattr(usage, "_add_one", add_one)
    return state


async def test_an_action_counts_for_the_user_and_the_site(counter):
    db = _Db()
    await usage.take(db, USER, "search")
    assert counter.taken == [("u1", "search", usage.USER_LIMITS["search"]), ("site", "search", usage.SITE_LIMITS["search"])]
    assert (db.commits, db.rollbacks) == (1, 0)


@pytest.mark.parametrize("full, text", [("u1", "You've used today's 20 searches"), ("site", "reached its limit for today")])
async def test_a_used_up_limit_counts_nothing(counter, full, text):
    counter.full.add(full)
    db = _Db()
    with pytest.raises(HTTPException) as refused:
        await usage.take(db, USER, "search")
    assert refused.value.status_code == 429 and text in refused.value.detail
    assert (db.commits, db.rollbacks) == (0, 1)


async def test_checking_before_the_model_is_called():
    most = usage.USER_LIMITS["search"]
    await usage.check(_Db({"u1": most - 1}), USER, "search")
    await usage.check(_Db({"g1": most}), GUEST, "search")  # guests have their own allowance
    for user, counts in ((USER, {"u1": most}), (GUEST, {"site": usage.SITE_LIMITS["search"]})):
        with pytest.raises(HTTPException) as refused:
            await usage.check(_Db(counts), user, "search")
        assert refused.value.status_code == 429


def test_the_day_changes_at_midnight_in_india(monkeypatch):
    from datetime import datetime

    class Clock(datetime):
        now_utc = datetime(2026, 12, 12, 18, 29)

        @classmethod
        def utcnow(cls):
            return cls.now_utc

    monkeypatch.setattr(usage, "datetime", Clock)
    assert usage.today() == date(2026, 12, 12)
    Clock.now_utc = datetime(2026, 12, 12, 18, 30)
    assert usage.today() == date(2026, 12, 13)


def _request(peer, **headers):
    return Request({"type": "http", "client": (peer, 1), "path": "/", "method": "GET",
                    "headers": [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]})


def test_a_visitors_address_cant_be_made_up():
    # Uvicorn has already put the address nginx saw in the request
    assert client_ip(_request("203.0.113.7", x_forwarded_for="1.1.1.1, 203.0.113.7", x_real_ip="1.1.1.1")) == "203.0.113.7"
    assert client_ip(_request("127.0.0.1", x_real_ip="203.0.113.7")) == "203.0.113.7"
    assert client_ip(_request("127.0.0.1", x_forwarded_for="1.1.1.1")) == "127.0.0.1"
    # Tries at a password are counted by address, even with a token attached
    assert login_key(_request("203.0.113.7", authorization="Bearer abc")) == "login-ip:203.0.113.7"


class _Engine:
    def __init__(self, error=None, wait=0):
        self.error, self.wait, self.queries = error, wait, 0

    def connect(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        pass

    async def execute(self, _):
        self.queries += 1
        await asyncio.sleep(self.wait)
        if self.error:
            raise self.error


async def test_health_follows_the_database():
    assert await DatabaseCheck(_Engine()).ok() is True
    assert await DatabaseCheck(_Engine(error=OSError("refused"))).ok() is False


async def test_a_database_that_hangs_counts_as_down(monkeypatch):
    monkeypatch.setattr("app.core.health.TIMEOUT_SECONDS", 0.01)
    assert await DatabaseCheck(_Engine(wait=5)).ok() is False


async def test_many_health_checks_share_one_query():
    engine = _Engine(wait=0.01)
    check = DatabaseCheck(engine)
    assert all(await asyncio.gather(*(check.ok() for _ in range(20))))
    assert engine.queries == 1
