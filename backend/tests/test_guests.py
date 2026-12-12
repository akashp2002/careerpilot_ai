"""Demo guests: the parts that don't need a database. Creating guests, the
limits and the cleanup run against Postgres (checked by hand and in E2E)."""

from datetime import datetime, timedelta
from types import SimpleNamespace

from app.demo import guests
import pytest
from fastapi import HTTPException

from app.demo.guests import GUEST_LIFETIME, LIMITS, charge, check_allowance, client_ip, demo_profile, guest_status


def _user(**kw):
    base = dict(id="guest-1", is_guest=True, created_at=datetime(2026, 1, 1, 12), guest_searches=1, guest_explanations=0,
                guest_uploads=0)
    return SimpleNamespace(**{**base, **kw})


def test_guest_status_reports_what_is_left():
    status = guest_status(_user())
    assert status["searches_left"] == LIMITS["search"] - 1
    assert status["explanations_left"] == LIMITS["explanation"]
    assert status["expires_at"] == (datetime(2026, 1, 1, 12) + GUEST_LIFETIME).isoformat() + "Z"
    assert guest_status(_user(is_guest=False)) is None


async def test_registered_users_are_never_charged():
    class NoDb:
        def __getattr__(self, name):
            raise AssertionError("a registered user's request touched the guest counters")

    await charge(NoDb(), _user(is_guest=False), "search")


def test_client_ip_prefers_the_proxy_headers():
    def request(headers, host="127.0.0.1"):
        return SimpleNamespace(headers=headers, client=SimpleNamespace(host=host))

    assert client_ip(request({"x-real-ip": "203.0.113.7"})) == "203.0.113.7"
    assert client_ip(request({"x-forwarded-for": "198.51.100.2, 10.0.0.1"})) == "198.51.100.2"
    assert client_ip(request({})) == "127.0.0.1"


def test_the_demo_profile_is_complete_and_synthetic():
    profile = demo_profile()
    assert profile["basics"]["name"].endswith("(sample candidate)")
    assert profile["basics"]["email"].endswith("@example.com")
    assert len(profile["skills"]) >= 15 and profile["experience"] and profile["projects"]
    assert profile["flagged_count"] == 0
    # Every column the profile table needs is there
    for key in ("raw_text", "verification_flags", "skill_sources", "text_sha256", "parser_version"):
        assert key in profile


def test_limits_can_be_set_from_the_environment(monkeypatch):
    monkeypatch.setenv("GUEST_SEARCH_LIMIT", "9")
    assert guests._limit("GUEST_SEARCH_LIMIT", 5) == 9
    monkeypatch.setenv("GUEST_SEARCH_LIMIT", "lots")
    assert guests._limit("GUEST_SEARCH_LIMIT", 5) == 5


def test_guests_expire_after_a_day():
    assert GUEST_LIFETIME == timedelta(hours=24)


def test_allowance_is_checked_without_counting():
    check_allowance(_user(guest_searches=LIMITS["search"] - 1), "search")  # one left: fine
    check_allowance(_user(is_guest=False, guest_searches=99), "search")  # registered: no limit
    with pytest.raises(HTTPException) as used_up:
        check_allowance(_user(guest_searches=LIMITS["search"]), "search")
    assert used_up.value.status_code == 429



class _FakeDb:
    """Records what keep_as_account does to the database."""

    def __init__(self, profile, sessions=()):
        self.profile, self.sessions = profile, list(sessions)
        self.deleted, self.executed, self.committed = [], [], False

    async def scalar(self, query):
        return self.profile

    async def scalars(self, query):
        return SimpleNamespace(all=lambda: self.sessions)

    async def execute(self, statement):
        self.executed.append(statement.table.name)

    async def delete(self, obj):
        self.deleted.append(obj)

    async def commit(self):
        self.committed = True


class _Checkpointer:
    def __init__(self):
        self.threads = []

    async def adelete_thread(self, session_id):
        self.threads.append(session_id)


async def test_a_guest_with_their_own_resume_keeps_everything():
    user = _user(guest_searches=3)
    db = _FakeDb(SimpleNamespace(raw_text="My own resume"), sessions=["s1"])
    checkpointer = _Checkpointer()

    assert await guests.keep_as_account(db, user, "me@example.com", "pw-123456", checkpointer) is True

    assert (user.is_guest, user.email, user.guest_searches) == (False, "me@example.com", 0)
    assert user.hashed_password != "pw-123456"
    assert db.deleted == db.executed == checkpointer.threads == [] and db.committed


async def test_a_guest_with_only_the_sample_resume_starts_clean():
    user = _user()
    sample = SimpleNamespace(raw_text=demo_profile()["raw_text"])
    db = _FakeDb(sample, sessions=["s1", "s2"])
    checkpointer = _Checkpointer()

    assert await guests.keep_as_account(db, user, "me@example.com", "pw-123456", checkpointer) is False

    assert user.is_guest is False and db.committed
    assert db.deleted == [sample]  # the sample resume
    assert set(db.executed) == {"search_runs", "match_feedback"}  # its searches and ratings
    assert checkpointer.threads == ["s1", "s2"]
