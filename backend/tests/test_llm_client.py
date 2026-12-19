import asyncio
from types import SimpleNamespace

import httpx
import pytest
from groq import BadRequestError, RateLimitError

from app.core import ai_log, llm_client


def _rate_limit_error(message: str, retry_after: str | None = None) -> RateLimitError:
    headers = {"retry-after": retry_after} if retry_after else {}
    response = httpx.Response(429, headers=headers, request=httpx.Request("POST", "https://api.groq.com"))
    return RateLimitError(message, response=response, body=None)


def _bad_request(code: str) -> BadRequestError:
    response = httpx.Response(400, request=httpx.Request("POST", "https://api.groq.com"))
    body = {"error": {"message": "Generated JSON does not match the expected schema.", "code": code}}
    return BadRequestError("Error code: 400", response=response, body=body)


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


async def test_a_caller_can_choose_the_quick_gemini_model(monkeypatch):
    _install_fakes(monkeypatch, [_rate_limit_error("Limit 100000 tokens per day")] * 2)
    asked = []

    async def generate(model, **kwargs):
        asked.append(model)
        return SimpleNamespace(text="{}")

    async def generate_stream(model, **kwargs):
        async def chunks():
            asked.append(model)
            yield SimpleNamespace(text="{}")
        return chunks()

    monkeypatch.setattr(llm_client, "gemini_client", SimpleNamespace(aio=SimpleNamespace(
        models=SimpleNamespace(generate_content=generate, generate_content_stream=generate_stream))))
    quick = llm_client.GEMINI_QUICK_MODEL
    await llm_client.get_structured_completion("s", "u", groq_model="m", gemini_model=quick)
    assert [t async for t in llm_client.stream_completion("s", "u", "m", gemini_model=quick)] == ["{}"]
    assert asked == [quick, quick]


async def _never(**kwargs):
    await asyncio.Event().wait()


async def test_a_silent_groq_is_given_up_on_when_the_caller_sets_a_limit(monkeypatch):
    ai_log._waiting.clear()
    _install_fakes(monkeypatch, [])
    monkeypatch.setattr(llm_client.groq_client.chat.completions, "create", _never)
    async with asyncio.timeout(5):
        reply = await llm_client.get_structured_completion("s", "u", groq_model="m", groq_seconds=0.02)
    assert reply == "from gemini"
    assert [(c["provider"], c["outcome"]) for c in ai_log._waiting] == [("groq", "timeout"), ("gemini", "ok")]


async def test_reading_a_scan_has_a_limit(monkeypatch):
    _install_fakes(monkeypatch, [])
    monkeypatch.setattr(llm_client.gemini_client.aio.models, "generate_content", _never)
    monkeypatch.setattr(llm_client, "SCAN_SECONDS", 0.02)
    with pytest.raises(TimeoutError):
        await llm_client.transcribe_pdf(b"%PDF")


async def test_falls_back_to_gemini_after_retries_run_out(monkeypatch):
    calls = _install_fakes(monkeypatch, [_rate_limit_error("slow down")] * 4)
    assert await _complete() == "from gemini"
    assert calls["groq"] == 4
    assert calls["sleeps"] == [1, 2, 4]


async def test_other_errors_are_not_swallowed(monkeypatch):
    _install_fakes(monkeypatch, [ValueError("bad request")])
    with pytest.raises(ValueError):
        await _complete()


async def test_waits_as_long_as_groq_asks_but_capped(monkeypatch):
    calls = _install_fakes(monkeypatch, [
        _rate_limit_error("slow down", retry_after="3.5"),
        _rate_limit_error("slow down", retry_after="25"),
        " ok ",
    ])
    assert await _complete() == "ok"
    assert calls["sleeps"] == [3.5, llm_client.MAX_RETRY_DELAY_SECONDS]


async def test_schema_mismatch_falls_back_to_gemini(monkeypatch):
    calls = _install_fakes(monkeypatch, [_bad_request("json_validate_failed")])
    result = await llm_client.get_structured_completion(
        "system", "user", groq_model="m", json_schema={"type": "object"})
    assert result == "from gemini"
    assert calls["groq"] == 1


async def test_other_bad_requests_are_raised(monkeypatch):
    _install_fakes(monkeypatch, [_bad_request("context_length_exceeded")])
    with pytest.raises(BadRequestError):
        await llm_client.get_structured_completion(
            "system", "user", groq_model="m", json_schema={"type": "object"})
