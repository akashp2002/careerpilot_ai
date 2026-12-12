"""AI call records, their daily summary and the ranking check's pass mark."""

import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import httpx
import pytest
from groq import BadRequestError, RateLimitError

from app import ai_report
from app.core import ai_log, llm_client
from evals.run_ranking_eval import BASELINE, find_drops


@pytest.fixture(autouse=True)
def empty():
    ai_log._waiting.clear()
    yield
    ai_log._waiting.clear()


def _error(kind, status, message):
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.groq.com"))
    return kind(message, response=response, body=None)


@pytest.mark.parametrize("error, outcome", [
    (_error(RateLimitError, 429, "Limit 8000 tokens per minute"), "rate_limited"),
    (_error(RateLimitError, 429, "Limit 100000 tokens per day (TPD)"), "daily_quota"),
    (_error(RateLimitError, 429, "Limit 1000 requests per day (RPD)"), "daily_quota"),
    (_error(BadRequestError, 400, "code: tool_use_failed"), "bad_answer"),
    (_error(BadRequestError, 400, "model not found"), "error"),
    (TimeoutError(), "timeout"),
    (asyncio.CancelledError(), "cancelled"),
    (ValueError("x"), "error"),
])
def test_failures_are_named_and_still_raised(error, outcome):
    with pytest.raises(type(error)):
        with ai_log.call("plan", "groq", "m"):
            raise error
    [record] = ai_log._waiting
    assert record["outcome"] == outcome and record["error"] == type(error).__name__


def _groq(monkeypatch, create):
    monkeypatch.setattr(llm_client, "groq_client", SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))


async def test_a_call_is_recorded_without_anything_people_wrote(monkeypatch):
    async def create(**kwargs):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Asha's answer"))],
                               usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30))
    _groq(monkeypatch, create)
    await llm_client.get_structured_completion("secret system", "Asha's resume", groq_model="big", step="resume")
    [record] = ai_log._waiting
    assert (record["step"], record["provider"], record["model"], record["outcome"]) == ("resume", "groq", "big", "ok")
    assert (record["input_tokens"], record["output_tokens"]) == (120, 30)
    assert "Asha" not in str(record) and "secret" not in str(record)


async def test_an_error_message_is_not_kept(monkeypatch):
    async def create(**kwargs):
        raise _error(BadRequestError, 400, "json_validate_failed: Asha Rao, 98765")

    async def gemini(**kwargs):
        return SimpleNamespace(text="{}", usage_metadata=SimpleNamespace(
            prompt_token_count=10, candidates_token_count=5, thoughts_token_count=None))
    _groq(monkeypatch, create)
    monkeypatch.setattr(llm_client, "gemini_client", SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=gemini))))
    await llm_client.get_structured_completion("s", "u", groq_model="m", json_schema={}, step="resume")
    groq, fallback = ai_log._waiting
    assert groq["outcome"] == "bad_answer" and "Asha" not in str(groq)
    assert (fallback["provider"], fallback["outcome"], fallback["output_tokens"]) == ("gemini", "ok", 5)


async def test_a_stream_records_its_tokens_and_being_left_early(monkeypatch):
    async def create(**kwargs):
        async def chunks():
            for text in ("a", "b"):
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
            yield SimpleNamespace(choices=[], x_groq=SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=7, completion_tokens=2)))
        return chunks()
    _groq(monkeypatch, create)
    stream = llm_client.stream_completion("s", "u", "m", step="explanation")
    assert [t async for t in stream] == ["a", "b"]
    stream = llm_client.stream_completion("s", "u", "m", step="explanation")
    await anext(stream)
    await stream.aclose()
    whole, left = ai_log._waiting
    assert (whole["outcome"], whole["input_tokens"], whole["output_tokens"]) == ("ok", 7, 2)
    assert left["outcome"] == "cancelled"


async def test_records_wait_while_the_database_is_away():
    ai_log.used_rules("plan")
    ai_log.bad_answer("chat")

    def away():
        raise ConnectionError
    with pytest.raises(ConnectionError):
        await ai_log.save(away)
    assert [r["step"] for r in ai_log._waiting] == ["plan", "chat"]

    saved = []

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, statement, rows):
            saved.extend(rows)

        async def commit(self):
            pass
    assert await ai_log.save(Session) == 2
    assert len(saved) == 2 and not ai_log._waiting
    assert await ai_log.save(away) == 0  # nothing to save, so the database isn't touched


def test_the_queue_cannot_grow_without_end():
    for _ in range(ai_log.MAX_WAITING + 50):
        ai_log.used_rules("plan")
    assert len(ai_log._waiting) == ai_log.MAX_WAITING


def test_summary_names_what_went_wrong():
    def row(step, provider, outcome, ms=0, tokens=0, model="big", error=None):
        return SimpleNamespace(step=step, provider=provider, outcome=outcome, duration_ms=ms, input_tokens=tokens,
                               output_tokens=0, model=model, error=error, created_at=datetime(2026, 12, 12, 10))
    day = date(2026, 12, 12)
    text = ai_report.summarize([
        row("plan", "groq", "ok", 1000, 1500), row("plan", "groq", "rate_limited"), row("plan", "app", "rules"),
        row("explanation", "gemini", "ok", 3000, 500, "flash"),
        row("chat", "groq", "error", error="AuthenticationError"),
    ], [SimpleNamespace(day=day, action="search", count=12)], day, day)
    assert "Planning searches: asked to slow down (groq), once" in text
    assert "Planning searches: no usable AI answer, so simple rules were used, once" in text
    assert "Chat and refinements: other error (groq, AuthenticationError), once" in text
    assert "1,500" in text and "12 of" in text
    plan = next(line for line in text.splitlines() if line.startswith("Planning searches"))
    assert plan.split()[2:4] == ["2", "50%"]
    assert "No AI calls" in ai_report.summarize([], [], day, day)


def test_the_ranking_check_allows_rounding_but_not_a_drop():
    import json
    standard = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert find_drops(standard, standard) == []
    assert find_drops({**standard, "ndcg@10": standard["ndcg@10"] - 0.005}, standard) == []
    assert find_drops({**standard, "ndcg@10": standard["ndcg@10"] - 0.03}, standard)
    assert find_drops({**standard, "bad_jobs_recommended": standard["bad_jobs_recommended"] + 1}, standard)
