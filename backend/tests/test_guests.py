"""Demo guests: the parts that don't need a database. Creating guests, the
limits and the cleanup run against Postgres (checked by hand and in E2E)."""

from datetime import datetime, timedelta
from types import SimpleNamespace

from app.demo import guests
from app.demo.guests import GUEST_LIFETIME, LIMITS, charge, client_ip, demo_profile, guest_status


def _user(**kw):
    base = dict(is_guest=True, created_at=datetime(2026, 1, 1, 12), guest_searches=1, guest_explanations=0,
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
