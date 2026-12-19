"""
Everything outside the agent, replaced: the job boards, the AI and the caches.

The job boards answer from the made-up market, at the lowest level there is
(the HTTP call to Adzuna and RemoteOK, the rows of the company index), so the
app's own search tools, title matching, removal of duplicates and age limits
all run.

The AI's replies are real ones, recorded. A request is looked up by the exact
text the model was sent:

  same request, same prompt     the recorded reply
  same request, prompt changed  the recorded reply, counted as `old_prompt`
  another request               what it answered at this point of the scenario
                                before, counted as `moved` (a changed score
                                changes what the planner is told)
  nothing like it recorded      the AI is "not available", counted as `missing`

Job postings are looked up one by one, not by the batch they were sent in: which
ones are read together changes with every change to the ranking.

With `ask_ai`, what isn't recorded is asked for real and saved.
"""

import asyncio
import hashlib
import json
import re
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import groq
import httpx

from app.agents import jd_analysis, matching, planner
from app.core import ai_log, llm_client
from app.core.job_analyzer import ANALYSIS_MODEL, BATCH_SCHEMA, BATCH_SYSTEM_PROMPT, analysis_excerpt
from app.core.job_locations import location_matches
from app.mcp_servers import job_board_client, job_board_server
from evals.agent.cloudflare import LimitReached
from evals.agent.market import Posting

RECORDINGS = Path(__file__).parent / "recordings.json"
READING_BATCH = 5
_URL = httpx.Request("POST", "https://example.com")


def _hash(*parts) -> str:
    text = "\n".join(p if isinstance(p, str) else json.dumps(p, sort_keys=True, default=str) for p in parts)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# ── Job boards ────────────────────────────────────────────────────────────────

class JobBoards:
    """The made-up market behind each board's own interface."""

    def __init__(self, postings: dict[str, Posting]):
        self.postings = postings
        self.down: set[str] = set()
        self.start()

    def start(self, down=()) -> None:
        self.down = set(down)
        self.adzuna_calls: list[dict] = []  # {"asked", "returned"}: the only calls with a quota

    def _on(self, board: str) -> list[Posting]:
        return sorted((p for p in self.postings.values() if p.board == board), key=lambda p: (p.days_old, p.id))

    @staticmethod
    def _posted(posting: Posting) -> datetime:
        return datetime.now(timezone.utc) - timedelta(days=posting.days_old, hours=1)

    async def get(self, url: str, params: dict | None = None) -> httpx.Response:
        """In place of the HTTP client of the job-board server."""
        request = httpx.Request("GET", "https://example.com")
        board = "adzuna" if "adzuna" in url else "remoteok"
        if board in self.down:
            return httpx.Response(503, request=request)
        data = self._adzuna(int(url.rsplit("/", 1)[1]), params) if board == "adzuna" else self._remoteok()
        return httpx.Response(200, json=data, request=request)

    def _adzuna(self, page: int, params: dict) -> dict:
        # Every word of the title, in any order, as the real one does
        wanted = set(re.findall(r"[a-z0-9+#.]+", params["title_only"].lower()))
        found = [p for p in self._on("adzuna")
                 if wanted <= set(re.findall(r"[a-z0-9+#.]+", p.title.lower()))
                 and p.days_old <= params["max_days_old"] and location_matches(p.place, False, params["where"])]
        size = params["results_per_page"]
        found = found[(page - 1) * size:page * size]
        self.adzuna_calls.append({"asked": f"{params['title_only']} in {params['where']}, page {page}",
                                  "returned": [p.id for p in found]})
        return {"results": [{
            "id": p.id.split("-")[1], "title": p.title, "company": {"display_name": p.company},
            "location": {"display_name": f"{p.place}, India"}, "description": p.shown,
            "salary_min": p.pay and p.pay[0], "salary_max": p.pay and p.pay[1],
            "redirect_url": f"https://example.com/{p.id}", "created": self._posted(p).isoformat(),
        } for p in found]}

    def _remoteok(self) -> list[dict]:
        return [{"legal": "made up"}, *({
            "id": p.id.split("-")[1], "position": p.title, "company": p.company,
            "location": "United States" if "usa" in p.tags else "Worldwide",
            "description": p.text.replace("\n", "<br>"), "tags": [s.lower() for s in p.required],
            "salary_min": p.pay and p.pay[0], "salary_max": p.pay and p.pay[1],
            "url": f"https://example.com/{p.id}", "date": self._posted(p).isoformat(),
        } for p in self._on("remoteok"))]

    def session(self):
        """In place of the database session that reads the company index. The
        query's own filter isn't run; the checks that follow it are."""
        if "company" in self.down:
            raise ConnectionError("the company index is down")
        rows = [SimpleNamespace(
            id=p.id, title=p.title, company=p.company, location="" if p.place == "Remote" else f"{p.place}, India",
            is_remote=p.remote, description=p.text, url=f"https://example.com/{p.id}",
            salary_min=p.pay and p.pay[0], salary_max=p.pay and p.pay[1], salary_currency=p.pay and p.currency,
            posted_at=self._posted(p).replace(tzinfo=None),
        ) for p in self._on("company") if p.days_old <= job_board_server.MAX_POSTING_AGE_DAYS]

        class Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                return None

            async def scalars(self, _query):
                return SimpleNamespace(all=lambda: rows)

        return Session()


# ── The AI ────────────────────────────────────────────────────────────────────

def _groq_error(kind: str) -> groq.APIStatusError:
    if kind == "daily_limit":
        return groq.RateLimitError("tokens per day", response=httpx.Response(429, request=_URL), body=None)
    return groq.BadRequestError(kind, response=httpx.Response(400, request=_URL), body={"error": {"code": kind}})


def _step_of(request: dict) -> str:
    tools = {t["function"]["name"] for t in request.get("tools") or []}
    if "submit_plan" in tools:
        return "plan"
    if "update_search" in tools:
        return "refine"
    schema = ((request.get("response_format") or {}).get("json_schema") or {}).get("schema") or request.get("schema")
    fields = set((schema or {}).get("properties") or {})
    return "read" if "jobs" in fields else "plan_in_one_call" if "search_terms" in fields else "settings"


class AI:
    """Both AI clients the app has, answering from recordings."""

    def __init__(self, ask_ai: bool = False, max_requests: int | None = None, host=None):
        saved = json.loads(RECORDINGS.read_text(encoding="utf-8")) if RECORDINGS.exists() else {}
        self.replies: dict[str, dict] = saved.get("replies", {})
        self.readings: dict[str, dict] = saved.get("readings", {})
        self.ask_ai, self.max_requests, self.spent = ask_ai, max_requests, 0
        self.requests: Counter = Counter()  # by model: the daily limit counts requests
        self.stopped: str | None = None  # why the real AI can't be asked any more
        # `host` runs the same models as Groq (see cloudflare.py)
        self._groq, self._gemini = host or llm_client.groq_client, llm_client.gemini_client
        self.host, self.units = "cloudflare" if host else "groq", 0.0
        self.by_place = {place: key for key, reply in self.replies.items() for place in reply["used_by"]}
        self.start("")
        self.groq = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self._groq_create)))
        self.gemini = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=self._gemini_create)))

    def start(self, scenario: str, down=()) -> None:
        self.scenario, self.down = scenario, set(down)
        self.turns: Counter = Counter()
        self.lookups: Counter = Counter()  # exact / old_prompt / moved / missing / asked
        self.tokens, self.seconds = 0, 0.0
        self.tools_called: list[str] = []

    def save(self) -> None:
        RECORDINGS.write_text(json.dumps({
            "about": "Real replies to the agent evaluation, recorded by: python -m evals.run_agent_eval --ai",
            "replies": dict(sorted(self.replies.items())), "readings": dict(sorted(self.readings.items())),
        }, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")

    # Looking a reply up, or asking for it

    async def _reply(self, provider: str, model: str, step: str, key: str, prompt: str, ask) -> dict:
        self.turns[step] += 1
        place = f"{self.scenario}/{provider}/{step}/{self.turns[step]}"
        found, how = self.replies.get(key), "exact"
        if found and found["prompt"] != prompt:
            how = "old_prompt"
        if (not found or how == "old_prompt") and self.ask_ai and not self.stopped:
            reply = await self._ask(model, ask)
            if reply:
                found, how = {"step": step, "prompt": prompt, "used_by": [], **reply}, "asked"
                self.replies[key] = found
        if not found and place in self.by_place and self.by_place[place] in self.replies:
            found, how = self.replies[self.by_place[place]], "moved"
        if not found:
            self.lookups["missing"] += 1
            raise _groq_error("daily_limit") if provider == "groq" else RuntimeError("no recorded reply")
        self.lookups[how] += 1
        if self.ask_ai and how in ("exact", "asked"):
            self._used(found, place, key)
        self.tokens += sum(found["tokens"])
        self.seconds += found["seconds"]
        if found.get("error"):
            raise _groq_error(found["error"])
        return found

    def _used(self, reply: dict, place: str, key: str) -> None:
        before = self.by_place.get(place)
        if before and before != key and before in self.replies:
            others = [p for p in self.replies[before]["used_by"] if p != place]
            self.replies[before]["used_by"] = others
            if not others:
                del self.replies[before]  # nothing asks this any more
        self.by_place[place] = key
        if place not in reply["used_by"]:
            reply["used_by"] = sorted([*reply["used_by"], place])

    async def _ask(self, model: str, ask) -> dict | None:
        """Asks the real AI, waiting out its per-minute limit and lost connections."""
        for attempt in range(12):
            if self.max_requests is not None and self.requests[model] >= self.max_requests:
                self.stopped = f"this run's limit of {self.max_requests} requests to {model} is used up"
                return None
            self.requests[model] += 1
            started = time.monotonic()
            try:
                reply = await ask()
            except groq.BadRequestError as e:
                code = next((c for c in ("json_validate_failed", "tool_use_failed") if c in str(e)), None)
                if not code:
                    raise
                reply = {"error": code, "tokens": [0, 0]}
            except LimitReached as e:
                self.stopped = str(e)
                return None
            except Exception as e:
                if ai_log.is_daily_quota_error(e):
                    self.stopped = "the AI's daily limit is used up"
                    return None
                passing = isinstance(e, (groq.RateLimitError, groq.APIConnectionError, groq.InternalServerError,
                                         httpx.TransportError)) or getattr(e, "code", None) in (429, 500, 503)
                if not passing:
                    raise
                wait = float(getattr(getattr(e, "response", None), "headers", {}).get("retry-after") or 5 * (attempt + 1))
                await asyncio.sleep(min(wait + 0.5, 60))
                continue
            self.spent += sum(reply["tokens"])
            return {**reply, "seconds": round(time.monotonic() - started, 2)}
        self.stopped = "the AI kept refusing calls"
        return None

    def _used_by(self, response) -> dict:
        self.units += getattr(response.usage, "neurons", None) or 0
        return {"host": self.host, "tokens": [response.usage.prompt_tokens, response.usage.completion_tokens]}

    # The two clients

    async def _groq_create(self, **request):
        if self.down & {"groq", "all_ai"}:
            raise _groq_error("daily_limit")
        step = _step_of(request)
        system, rest = request["messages"][0]["content"], request["messages"][1:]
        if step == "read":
            return _groq_message(await self._read(json.loads(rest[0]["content"]), [0, 0]))

        async def ask() -> dict:
            response = await self._groq.chat.completions.create(**request)
            message = response.choices[0].message
            return {"content": message.content or "",
                    "tool_calls": [[c.id, c.function.name, c.function.arguments] for c in message.tool_calls or []],
                    **self._used_by(response)}

        prompt = _hash(request["model"], system, request.get("tools"), request.get("response_format"))
        reply = await self._reply("groq", request["model"], step, _hash(step, rest, request.get("tool_choice")), prompt, ask)
        self.tools_called += [name for _, name, _ in reply.get("tool_calls") or []]
        return _groq_message(reply)

    async def _gemini_create(self, model: str, contents: str, config: dict):
        if "all_ai" in self.down:
            raise RuntimeError("the AI is down")
        step = _step_of({"schema": config.get("response_json_schema")})
        if step == "read":
            # Switching over is what's tested here, not how Gemini reads
            return _gemini_message(await self._read(json.loads(contents[contents.rindex("\n\n[") + 2:]), [0, 0]))

        async def ask() -> dict:
            response = await self._gemini.aio.models.generate_content(model=model, contents=contents, config=config)
            usage = response.usage_metadata
            return {"content": response.text or "", "tokens": [
                usage.prompt_token_count or 0, (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)]}

        return _gemini_message(await self._reply("gemini", model, step, _hash("gemini", step, contents), _hash(model), ask))

    # Reading job postings

    async def _read(self, listings: list[dict], tokens: list[int]) -> dict:
        prompt = _reading_prompt()
        jobs, seconds = [], 0.0
        for listing in listings:
            reading = self.readings.get(_reading_key(listing))
            if not reading:
                self.lookups["missing"] += 1
                continue
            self.lookups["exact" if reading["prompt"] == prompt else "old_prompt"] += 1
            jobs.append({"index": listing["index"], **reading["analysis"]})
            tokens = [tokens[0] + reading["tokens"][0], tokens[1] + reading["tokens"][1]]
            seconds = max(seconds, reading["seconds"])
        self.tokens += sum(tokens)
        if not jobs:
            raise _groq_error("daily_limit")
        return {"content": json.dumps({"jobs": jobs}), "tokens": tokens, "seconds": seconds}

    async def read_market(self, postings: dict[str, Posting]) -> None:
        """Has the model read every posting it hasn't, in batches as the app sends them."""
        prompt = _reading_prompt()
        listings = [{"title": p.title, "description": analysis_excerpt(
            p.text.replace("\n\n", "\n") if p.board == "remoteok" else job_board_server.clean_description(p.shown))}
            for p in postings.values()]
        left = [x for x in {_reading_key(x): x for x in listings}.values()
                if self.readings.get(_reading_key(x), {}).get("prompt") != prompt]
        for start in range(0, len(left), READING_BATCH):
            batch = [{"index": i, **x} for i, x in enumerate(left[start:start + READING_BATCH])]

            async def ask() -> dict:
                response = await self._groq.chat.completions.create(
                    model=ANALYSIS_MODEL, temperature=0, reasoning_effort="low", include_reasoning=False,
                    max_completion_tokens=2048,
                    messages=[{"role": "system", "content": BATCH_SYSTEM_PROMPT},
                              {"role": "user", "content": json.dumps(batch, ensure_ascii=False)}],
                    response_format={"type": "json_schema", "json_schema": {
                        "name": "job_analyses", "schema": BATCH_SCHEMA, "strict": True}})
                return {"content": response.choices[0].message.content or "",
                        **self._used_by(response)}

            reply = await self._ask(ANALYSIS_MODEL, ask)
            if reply is None:
                return
            if reply.get("error") or not reply["content"]:
                continue  # asked again next time
            for analysis in json.loads(reply["content"])["jobs"]:
                index = analysis.pop("index")
                if 0 <= index < len(batch):
                    self.readings[_reading_key(batch[index])] = {
                        "title": batch[index]["title"], "host": reply["host"], "prompt": prompt, "analysis": analysis,
                        "tokens": [round(t / len(batch)) for t in reply["tokens"]], "seconds": reply["seconds"]}
            self.save()


def _reading_key(listing: dict) -> str:
    return _hash(listing["title"], " ".join(listing["description"].split()))


def _reading_prompt() -> str:
    return _hash(ANALYSIS_MODEL, BATCH_SYSTEM_PROMPT, BATCH_SCHEMA)


def _groq_message(reply: dict):
    calls = [SimpleNamespace(id=id_, function=SimpleNamespace(name=name, arguments=arguments))
             for id_, name, arguments in reply.get("tool_calls") or []]
    message = SimpleNamespace(content=reply["content"], tool_calls=calls or None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=SimpleNamespace(
        prompt_tokens=reply["tokens"][0], completion_tokens=reply["tokens"][1]))


def _gemini_message(reply: dict):
    return SimpleNamespace(text=reply["content"], usage_metadata=SimpleNamespace(
        prompt_token_count=reply["tokens"][0], candidates_token_count=reply["tokens"][1], thoughts_token_count=0))


# ── Putting them in place ─────────────────────────────────────────────────────

@contextmanager
def replaced(boards: JobBoards, ai: AI, votes: list[dict]):
    """The app with these boards, this AI and these ratings, and nothing cached."""
    async def nothing(*_):
        return None

    async def no_analyses(_):
        return {}

    async def load_votes(_user):
        return votes

    job_board_client.clear_cache()
    with (patch.object(job_board_server, "_http", lambda: boards),
          patch.object(job_board_server, "AsyncSessionLocal", boards.session),
          patch.object(job_board_server, "_remoteok_feed", None),
          patch.object(job_board_server, "_adzuna_pacer", job_board_server.CallPacer(10 ** 6)),
          patch.object(llm_client, "groq_client", ai.groq),
          patch.object(llm_client, "gemini_client", ai.gemini),
          patch.object(planner, "_get_cached_plan", nothing),
          patch.object(planner, "_save_cached_plan", nothing),
          patch.object(jd_analysis, "get_cached_analyses", no_analyses),
          patch.object(jd_analysis, "save_to_cache", nothing),
          patch.object(matching, "load_votes", load_votes)):
        yield
    job_board_client.clear_cache()
