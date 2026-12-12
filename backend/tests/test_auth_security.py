"""The login secret has no public fallback, and sign-ups are limited."""
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api import auth
from app.core import security
from app.core.database import get_db
from app.core.rate_limit import limiter


@pytest.mark.parametrize("value", [None, "", "  ", *security._PUBLIC_SECRETS])
def test_the_app_refuses_a_missing_or_public_login_secret(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    else:
        monkeypatch.setenv("JWT_SECRET_KEY", value)
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        security._jwt_secret()


def test_sign_ups_are_limited_per_address(monkeypatch):
    class Db:
        def add(self, _): pass
        async def commit(self): pass

    async def new_email(*_): pass

    monkeypatch.setattr(auth, "_check_new_email", new_email)
    monkeypatch.setattr(auth, "get_password_hash", lambda _: "hash")
    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(auth.router)
    app.dependency_overrides[get_db] = lambda: Db()
    client = TestClient(app, client=("127.0.0.1", 5000))  # as behind nginx

    def sign_up(address, token=None):
        headers = {"x-real-ip": address} | ({"Authorization": f"Bearer {token}"} if token else {})
        return client.post("/api/auth/register", headers=headers, json={"email": "a@example.com", "password": "long enough"})

    limiter.reset()
    try:
        replies = [sign_up("203.0.113.7") for _ in range(20)]
        assert {r.status_code for r in replies} == {200}
        assert sign_up("203.0.113.7").status_code == 429
        # the new account's token doesn't get round it
        assert sign_up("203.0.113.7", replies[0].json()["access_token"]).status_code == 429
        assert sign_up("198.51.100.2").status_code == 200
    finally:
        limiter.reset()


@pytest.mark.parametrize("length, accepted", [(1, False), (7, False), (8, True), (200, True), (201, False)])
def test_a_new_password_needs_a_sensible_length(length, accepted):
    if accepted:
        auth._check_new_password("x" * length)
    else:
        with pytest.raises(HTTPException) as refused:
            auth._check_new_password("x" * length)
        assert refused.value.status_code == 400 and "characters" in refused.value.detail
