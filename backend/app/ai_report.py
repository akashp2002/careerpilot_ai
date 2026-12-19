"""
How the AI did: calls, failures, switches to Gemini, speed and tokens.

    python -m app.ai_report             # today
    python -m app.ai_report --days 7    # today and the 6 days before it

Days start at midnight in India, like the daily limits. Records are kept for
30 days (app/core/ai_log.py) and daily counts for 7 (app/core/usage.py).
"""

import argparse
import asyncio
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
from statistics import median

from sqlalchemy import select

from app.core import ai_log, usage
from app.models.db_models import AICall, UsageCounter

STEPS = {"resume": "Reading resumes", "chat": "Chat and refinements", "plan": "Planning searches",
         "job_analysis": "Reading job posts", "explanation": "Match explanations",
         "evidence": "Checking evidence"}
PROBLEMS = {ai_log.RATE_LIMITED: "asked to slow down", ai_log.DAILY_QUOTA: "daily quota used up",
            ai_log.BAD_ANSWER: "unusable answer", ai_log.TIMEOUT: "too slow", ai_log.CANCELLED: "stopped early",
            ai_log.ERROR: "other error"}


def _times(count: int) -> str:
    return "once" if count == 1 else f"{count} times"


def summarize(calls: list, site_counts: list, first_day, last_day) -> str:
    period = f"{first_day}" if first_day == last_day else f"{first_day} to {last_day}"
    lines = [f"AI calls, {period} (India time)", ""]
    real = [c for c in calls if c.provider != "app"]
    if not calls:
        lines.append("No AI calls recorded.")
    else:
        lines.append(f"{'Step':<22}{'Calls':>7}{'Worked':>8}{'Gemini':>8}{'Typical':>9}{'Slowest':>9}{'Tokens':>10}")
        by_step = defaultdict(list)
        for c in real:
            by_step[c.step].append(c)
        for step in [*STEPS, *sorted(set(by_step) - set(STEPS))]:
            rows = by_step.get(step)
            if not rows:
                continue
            ok = [c for c in rows if c.outcome == ai_log.OK]
            seconds = [c.duration_ms / 1000 for c in ok]
            typical = f"{median(seconds):.1f}s" if seconds else "-"
            slowest = f"{max(seconds):.1f}s" if seconds else "-"
            lines.append(f"{STEPS.get(step, step):<22}{len(rows):>7}{len(ok) * 100 // len(rows):>7}%"
                         f"{sum(c.provider == 'gemini' for c in rows):>8}{typical:>9}{slowest:>9}"
                         f"{sum(c.input_tokens + c.output_tokens for c in rows):>10,}")

        lines += ["", "Tokens per model, per day"]
        tokens = defaultdict(int)
        for c in real:
            if c.input_tokens or c.output_tokens:
                tokens[((c.created_at + usage.DAY_STARTS).date(), c.model)] += c.input_tokens + c.output_tokens
        lines += [f"  {day}  {model:<28}{count:>10,}" for (day, model), count in sorted(tokens.items())] or ["  none"]

        lines += ["", "Problems"]
        problems = Counter((c.step, c.provider, c.outcome, c.error if c.outcome == ai_log.ERROR else None)
                           for c in calls if c.outcome in PROBLEMS)
        for (step, provider, outcome, error), count in problems.most_common():
            who = "" if provider == "app" else f" ({provider}{', ' + error if error else ''})"
            lines.append(f"  {STEPS.get(step, step)}: {PROBLEMS[outcome]}{who}, {_times(count)}")
        rules = Counter(c.step for c in calls if c.outcome == ai_log.RULES)
        for step, count in rules.most_common():
            lines.append(f"  {STEPS.get(step, step)}: no usable AI answer, so simple rules were used, {_times(count)}")
        if not problems and not rules:
            lines.append("  none")

    lines += ["", "Whole-site use against the daily limits"]
    lines += [f"  {row.day}  {usage.NAMES.get(row.action, row.action):<28}{row.count:>5} of "
              f"{usage.SITE_LIMITS.get(row.action, '?')}" for row in site_counts] or ["  none"]
    return "\n".join(lines)


async def report(db, days: int) -> str:
    last_day = usage.today()
    first_day = last_day - timedelta(days=days - 1)
    since = datetime.combine(first_day, time()) - usage.DAY_STARTS
    calls = (await db.scalars(select(AICall).where(AICall.created_at >= since).order_by(AICall.id))).all()
    counts = (await db.scalars(select(UsageCounter).where(
        UsageCounter.owner == usage.SITE, UsageCounter.day >= first_day,
    ).order_by(UsageCounter.day, UsageCounter.action))).all()
    return summarize(calls, counts, first_day, last_day)


async def _main(days: int) -> None:
    from app.core.database import AsyncSessionLocal, engine
    async with AsyncSessionLocal() as db:
        print(await report(db, days))
    await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=1, choices=range(1, ai_log.KEEP_DAYS + 1), metavar="1-30")
    asyncio.run(_main(parser.parse_args().days))
