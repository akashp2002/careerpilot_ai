"""
Does the agent do what people ask? Runs the whole agent through scenarios in a
made-up job market (evals/agent) and scores what the user would have got.

    python -m evals.run_agent_eval                  # recorded AI replies: free, and what runs before every deploy
    python -m evals.run_agent_eval --ai             # asks the real AI whatever isn't recorded for the current
                                                    # prompts, saves the replies and scores them
    python -m evals.run_agent_eval --only typos     # one scenario, or a group ("failure"), with details
    python -m evals.run_agent_eval --update         # accept the current scores as the new standard

With recorded replies this tests the code around the AI. To know whether a new
prompt or model is better, run it with --ai: only the replies that the change
affects are asked again. The replies come from the app's own models, run by
Cloudflare (evals/agent/cloudflare.py), because the live app needs the Groq
quota; --host groq asks Groq itself. A run that reaches --max-requests or the
day's free amount stops, and carries on when it's run again.

It exits with 1 when a score drops below evals/agent/baseline.json.
"""

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
# The app's modules want these when they load; without --ai nothing uses them
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://unused:unused@localhost/unused")
os.environ.setdefault("GROQ_API_KEY", "unused")
os.environ.setdefault("GEMINI_API_KEY", "unused")
for name in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
    os.environ[name] = "false"

from evals.agent import market  # noqa: E402
from evals.agent import cloudflare  # noqa: E402
from evals.agent.play import load_candidates, load_scenarios, play  # noqa: E402
from evals.agent.scoring import mark, summarize  # noqa: E402
from evals.agent.world import AI, JobBoards  # noqa: E402

BASELINE = Path(__file__).parent / "agent" / "baseline.json"
# How far a score may fall before it stops a deploy. Other processors round
# differently, which can swap two nearly equal jobs
ALLOWED_DROP = {"task_success": 0.021, "constraints_kept": 0.005, "good_matches_defensible": 0.02,
                "right_jobs_read": 0.03, "right_jobs_in_first_10": 0.03, "recovered_from_failures": 0.0,
                "search_or_ask_right": 0.0, "feedback_kept_right_jobs": 0.0}


async def run(scenarios: list[dict], ai: AI, show_progress: bool = False) -> list[dict]:
    postings, candidates = market.load(), load_candidates()
    boards = JobBoards(postings)
    if ai.ask_ai:
        await ai.read_market(postings)
    marks = []
    for scenario in scenarios:
        if ai.stopped:
            break
        played = await play(scenario, candidates, boards, ai)
        if ai.ask_ai:
            ai.save()
        if ai.stopped:
            break  # cut off halfway: not a result
        marks.append(mark(played, postings, candidates))
        if show_progress:
            print(f"  {'ok  ' if marks[-1]['success'] else 'FAIL'} {scenario['id']}", flush=True)
    return marks


def find_drops(now: dict, baseline: dict) -> list[str]:
    return [f"{name} fell from {baseline[name]} to {now[name]}" for name, allowed in ALLOWED_DROP.items()
            if now.get(name) is not None and baseline.get(name) is not None and now[name] < baseline[name] - allowed]


def report(marks: list[dict], scores: dict, baseline: dict) -> None:
    print(f"\n{sum(m['success'] for m in marks)} of {len(marks)} scenarios succeeded")
    for group in dict.fromkeys(m["group"] for m in marks):
        ours = [m for m in marks if m["group"] == group]
        print(f"  {group:<24}{sum(m['success'] for m in ours)} of {len(ours)}")
    print()
    for name, value in scores.items():
        print(f"{name:<30}{str(value):>8}" + (f"   standard {baseline[name]}" if name in baseline else ""))
    print("\nFailed:" if any(not m["success"] for m in marks) else "\nNone failed.")
    for m in marks:
        if not m["success"]:
            print(f"- {m['id']}: " + "; ".join(m["why"]))
    mistakes = Counter(x for m in marks for x in m.get("mistake_list") or [])
    if mistakes:
        print("\nShown as a good match, and shouldn't be:")
        for text, count in mistakes.most_common(12):
            print(f"- {text} ({count} scenario{'s' if count > 1 else ''})")


def report_recordings(marks: list[dict]) -> None:
    found = Counter()
    for m in marks:
        found.update(m["lookups"])
    if found["old_prompt"]:
        print(f"\nWARNING: {found['old_prompt']} AI replies were recorded with an older prompt or model, so this run "
              "doesn't test the current one. Run with --ai.")
    if found["moved"] or found["missing"]:
        print(f"\nNote: {found['moved']} AI replies answered a slightly different request, and {found['missing']} weren't "
              f"recorded (of {sum(found.values())}). Run with --ai to bring them up to date.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ai", action="store_true")
    parser.add_argument("--max-requests", type=int, default=40, help="to each model, in this run")
    parser.add_argument("--host", choices=["cloudflare", "groq"], default="cloudflare")
    parser.add_argument("--only", nargs="*", help="scenario ids or groups")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--json", type=Path, help="also write every scenario's marks to this file")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)

    scenarios = load_scenarios()
    if args.only:
        scenarios = [s for s in scenarios if s["id"] in args.only or s["group"] in args.only]
        if not scenarios:
            raise SystemExit("No scenario has that name.")
    host = cloudflare.from_env() if args.ai and args.host == "cloudflare" else None
    if args.ai and args.host == "cloudflare" and not host:
        raise SystemExit("Set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN in .env, or use --host groq.")
    ai = AI(ask_ai=args.ai, max_requests=args.max_requests, host=host)
    started = time.monotonic()
    marks = asyncio.run(run(scenarios, ai, show_progress=True))
    if args.json:
        args.json.write_text(json.dumps(marks, indent=1), encoding="utf-8")
    if args.ai:
        print(f"\nAsked the real AI: {dict(ai.requests)} requests, {ai.spent:,} tokens"
              + (f", {ai.units:,.0f} of Cloudflare's 10,000 free units a day" if host else ""))
    if ai.stopped:
        print(f"Stopped after {len(marks)} of {len(scenarios)} scenarios: {ai.stopped}. "
              "What was recorded is saved; run it again to carry on.")
    if not marks:
        sys.exit(1)
    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    scores = summarize(marks)
    complete = not args.only and not ai.stopped
    report(marks, scores, baseline if complete else {})
    report_recordings(marks)
    print(f"\n({time.monotonic() - started:.0f} s)")
    if not complete:
        return
    if args.update:
        BASELINE.write_text(json.dumps(scores, indent=1) + "\n", encoding="utf-8", newline="\n")
        print("Saved as the new standard.")
        return
    drops = find_drops(scores, baseline)
    if drops:
        print("\nThe agent got worse:\n" + "\n".join(f"- {drop}" for drop in drops))
        print("If that's intended, run: python -m evals.run_agent_eval --update")
        sys.exit(1)
    print("\nThe agent is as good as the standard.")


if __name__ == "__main__":
    main()
