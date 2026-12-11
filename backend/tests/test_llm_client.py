from types import SimpleNamespace

import httpx
import pytest
from groq import RateLimitError

from app.core import llm_client


def _rate_limit_error(message: str) -> RateLimitError:
    response = httpx.Response(429, request=httpx.Request("POST", "https://api.groq.com"))
    return RateLimitError(message, response=response, body=None)


def _completion(text: str):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])


def _install_fakes(monkeypatch, groq_outcomes):
    """groq_outcomes: list of exceptions or strings, consumed per call."""
    outcomes = list(groq_outcomes)
    calls = {"groq": 0, "gemini": 0, "sleeps": []}

    async def groq_create(**kwargs):
        calls["groq"] += 1
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _completion(outcome)

    async def gemini_generate(**kwargs):
        calls["gemini"] += 1
        return SimpleNamespace(text=" from gemini ")

    async def fake_sleep(seconds):
        calls["sleeps"].append(seconds)

    monkeypatch.setattr(llm_client, "groq_client", SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=groq_create))))
    monkeypatch.setattr(llm_client, "gemini_client", SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=gemini_generate))))
    monkeypatch.setattr(llm_client.asyncio, "sleep", fake_sleep)
    return calls


async def _complete():
    return await llm_client.get_structured_completion("system", "user", groq_model="m", base_delay=1)


async def test_retries_with_async_backoff_then_succeeds(monkeypatch):
    calls = _install_fakes(monkeypatch, [_rate_limit_error("slow down"), " ok "])
    assert await _complete() == "ok"
    assert calls["sleeps"] == [1]
    assert calls["gemini"] == 0


async def test_daily_quota_goes_straight_to_gemini(monkeypatch):
    calls = _install_fakes(monkeypatch, [_rate_limit_error("Limit 100000 tokens per day")])
    assert await _complete() == "from gemini"
    assert calls["groq"] == 1
    assert calls["sleeps"] == []


async def test_falls_back_to_gemini_after_retries_run_out(monkeypatch):
    calls = _install_fakes(monkeypatch, [_rate_limit_error("slow down")] * 4)
    assert await _complete() == "from gemini"
    assert calls["groq"] == 4
    assert calls["sleeps"] == [1, 2, 4]


async def test_other_errors_are_not_swallowed(monkeypatch):
    _install_fakes(monkeypatch, [ValueError("bad request")])
    with pytest.raises(ValueError):
        await _complete()
