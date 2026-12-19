"""
The models the app uses on Groq, run by Cloudflare Workers AI instead.

Only for recording the AI's replies to the evaluation (run_agent_eval --ai), so
that it doesn't use up the Groq quota the live app depends on. The app never
imports this. It wants CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN in .env.

The free plan gives 10,000 "neurons" a day, which start again at 00:00 UTC.
Every answer says how many it took.
"""

import json
import os
from types import SimpleNamespace

import groq
import httpx


class LimitReached(Exception):
    """The free amount of the day is used up."""


class Cloudflare:
    """Takes the calls the app makes to Groq's client, and answers like it."""

    def __init__(self, account: str, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self._url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/chat/completions"
        self._options = {"headers": {"Authorization": f"Bearer {token}"}, "timeout": 120, "transport": transport}
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **request):
        request.pop("include_reasoning", None)  # Groq's own option
        async with httpx.AsyncClient(**self._options) as client:
            response = await client.post(self._url, json={**request, "model": f"@cf/{request['model']}"})
        if response.status_code != 200:
            _raise(response)
        data = response.json()
        message = data["choices"][0]["message"]
        content = message.get("content") or ""
        if request.get("response_format") and not _is_json(content):
            # What Groq says when the answer doesn't follow the schema
            raise groq.BadRequestError("json_validate_failed", response=response, body=None)
        calls = [SimpleNamespace(id=c["id"], function=SimpleNamespace(**c["function"]))
                 for c in message.get("tool_calls") or []]
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls or None))],
            usage=SimpleNamespace(**{name: data["usage"].get(name) or 0
                                     for name in ("prompt_tokens", "completion_tokens", "neurons")}))


def _raise(response: httpx.Response) -> None:
    text = response.text[:300]
    if response.status_code == 429 and ("neuron" in text.lower() or "daily" in text.lower()):
        raise LimitReached("Cloudflare's free amount of today is used up")
    kinds = {400: groq.BadRequestError, 401: groq.AuthenticationError, 403: groq.PermissionDeniedError,
             429: groq.RateLimitError}
    kind = kinds.get(response.status_code, groq.InternalServerError if response.status_code >= 500 else groq.APIStatusError)
    raise kind(text, response=response, body=None)


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def from_env() -> Cloudflare | None:
    account, token = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip(), os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    return Cloudflare(account, token) if account and token else None
